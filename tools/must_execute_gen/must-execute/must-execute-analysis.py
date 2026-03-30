#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import logging
import os
import pickle
import sys
import time
import networkx as nx
from contextlib import contextmanager
from pathlib import Path
from typing import Dict, Tuple, List, Set, Any, Optional

from dataclasses import dataclass
from cluster import Cluster
import gc
from pympler import asizeof

from util import (
    parse_ll,
    parse_cfg_dot,
    get_loc_of_debug_id,
    dot2intraCFG,
    get_interCFG,
)

# ------------------------------------------------------------------------------
# Logging helpers
# ------------------------------------------------------------------------------
logger = logging.getLogger("must-exec")


def setup_logging(level: str = "INFO") -> None:
    lvl = getattr(logging, level.upper(), logging.INFO)
    logging.basicConfig(
        level=lvl,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


@contextmanager
def timed(msg: str):
    start = time.time()
    logger.info("%s...", msg)
    try:
        yield
    finally:
        logger.info("%s: %.2fs", msg, time.time() - start)


# ------------------------------------------------------------------------------
# Core pipeline steps
# ------------------------------------------------------------------------------


def load_ll_debug_info(
    ll_path: Path,
) -> Tuple[Dict[int, str], Dict[str, Dict[int, str]]]:
    """Parse .ll into (debug_info_dict, block_dict)."""
    debug_info_dict, block_dict = parse_ll(str(ll_path))
    logger.info("debug entries: %d", len(debug_info_dict))
    logger.info("functions with blocks: %d", len(block_dict))
    # peek few entries for sanity
    for i, (dbg_id, dbg) in enumerate(list(debug_info_dict.items())[:10]):
        logger.debug("  sample #%d: id=%s info=%s", i, dbg_id, dbg)
    n_blocks = sum(len(blocks) for blocks in block_dict.values())
    logger.info("total basic blocks: %d", n_blocks)
    return debug_info_dict, block_dict


def list_dot_files(dot_dir: Path) -> List[Path]:
    files = sorted(p for p in dot_dir.iterdir() if p.suffix == ".dot")
    logger.info("dot files: %d", len(files))
    for p in files[:10]:
        logger.debug("  %s", p.name)
    return files


def parse_dot_graphs(
    dot_files: List[Path],
    functions: List[str],
    block_dict: Dict[str, Dict[int, str]],
) -> Dict[str, Dict[str, Any]]:
    dot_graphs: Dict[str, Dict[str, Any]] = {}
    with timed("Parsing dot files"):
        start = time.time()
        for i, dot_file in enumerate(dot_files, 1):
            func_name = dot_file.name.lstrip(".").split(".dot")[0]
            if func_name not in block_dict:
                raise ValueError(
                    f"Function {func_name} not found in block_dict"
                )
            try:
                graph_dict = parse_cfg_dot(
                    str(dot_file), functions, block_dict[func_name]
                )
            except ValueError as e:
                logger.warning(
                    "Skipping %s: %s", func_name, e
                )
                continue
            func_name = graph_dict["function"]
            dot_graphs[func_name] = graph_dict
            logger.info(
                "(avg %.2fs) %d/%d parsed %s, %d nodes",
                (time.time() - start) / i,
                i,
                len(dot_files),
                func_name,
                len(graph_dict.get("nodes", {})),
            )
    logger.info("parsed graphs: %d", len(dot_graphs))
    return dot_graphs


def enrich_nodes_with_debug(
    dot_graphs: Dict[str, Dict[str, Any]],
    debug_info_dict: Dict[int, str],
    base_path: str,
) -> None:
    """Attach file/lines to each node in dot_graphs in-place."""
    debug2loc: Dict[int, Tuple[str, int]] = {}
    for func_name, graph in dot_graphs.items():
        logger.info("Annotating function: %s", func_name)
        for node_name, node_info in graph.get("nodes", {}).items():
            loc_file: str = ""
            loc_lines: Set[int] = set()
            for dbg_id in node_info.get("dbg_ids", []) or []:
                filename, line = get_loc_of_debug_id(
                    debug_info_dict, dbg_id, debug2loc
                )
                logger.debug(f"  dbg_id={dbg_id} -> {filename}:{line}")
                if not filename or line is None:
                    continue
                
                # Skip files outside the base_path (e.g., system headers)
                try:
                    normalized_filename = os.path.normpath(filename)
                    normalized_base = os.path.normpath(base_path)
                    if not normalized_filename.startswith(normalized_base):
                        logger.debug(f"  Skipping file outside base_path: {filename}")
                        continue
                except (ValueError, TypeError):
                    # Handle any path normalization errors
                    logger.debug(f"  Skipping file due to path error: {filename}")
                    continue
                
                if not loc_file:
                    loc_file = filename
                else:
                    # Handle conflicts by preferring the first file or logging warning
                    if loc_file != filename:
                        logger.warning(
                            f"Conflicting files in node {node_name} of {func_name}: "
                            f"{loc_file} vs {filename}. Using {loc_file}."
                        )
                        continue
                loc_lines.add(line)
            
            # Only set file/lines if we found valid locations within base_path
            if loc_file:
                node_info["file"] = os.path.relpath(
                    os.path.normpath(loc_file), base_path
                )
                node_info["lines"] = sorted(loc_lines)
            else:
                node_info["file"] = ""
                node_info["lines"] = []



def build_intra_cfgs(dot_graphs: Dict[str, Dict[str, Any]]):
    intra_cfgs = {}
    for func_name, graph in dot_graphs.items():
        logger.info("Building intra-CFG: %s", func_name)
        intra_cfgs[func_name] = dot2intraCFG(graph)
    return intra_cfgs


def build_inter_cfg(intra_cfgs):
    return get_interCFG(intra_cfgs)


def compute_must_together(inter_cfg) -> None:
    with timed("Must together set computation"):
        inter_cfg.compute_must_together_set(debug=True)


def lift_graph(G: nx.DiGraph, newlv: int):
    sccs = list(nx.strongly_connected_components(G))
    C = nx.condensation(G, sccs)

    cid2newnode: Dict[int, Cluster] = {}
    H = nx.DiGraph()
    for cid in C.nodes():
        members: Set[Cluster] = C.nodes[cid]['members']
        new_node = Cluster(lv=newlv, idx=cid)
        # new_node.lower = members
        for m in members:
            m.higher = new_node
            new_node.size += m.size
        cid2newnode[cid] = new_node
        H.add_node(new_node)
    
    for u, v in C.edges():
        H.add_edge(cid2newnode[u], cid2newnode[v])

    # free all completed objects
    del C, sccs, cid2newnode
    gc.collect()
    return H


def compute_must_together_myself(inter_cfg) -> Tuple[Dict[str, Dict[int, Cluster]], nx.DiGraph, nx.DiGraph]:
    with timed("Must together set computation"):
        # loc2bb: file -> line -> bb_cluster
        loc2bb: Dict[str, Dict[int, Cluster]] = {}
        bb2cluster: Dict[Tuple[str, str], Cluster] = {}
        bb_cluster_max_idx = 0
        for func in inter_cfg.funcs.values():
            if func.intra_cfg is None:
                raise ValueError(f"Intra CFG not set for function {func.name}")
            intra_cfg = func.intra_cfg
            if not intra_cfg.dom_dict:
                intra_cfg.compute_dominator()
            if not intra_cfg.pdom_dict:
                intra_cfg.compute_post_dominator()
            filename = intra_cfg._get_node(intra_cfg.get_nodes()[0]).file
            for bb_name in func.intra_cfg.get_nodes():
                bb_node = intra_cfg._get_node(bb_name)
                bb_cluster = Cluster(lv=1, idx=bb_cluster_max_idx)
                bb2cluster[(func.name, bb_name)] = bb_cluster
                bb_cluster_max_idx += 1
                if bb_node.lines:
                    for line in bb_node.lines:
                        if filename not in loc2bb:
                            loc2bb[filename] = {}
                        loc2bb[filename][line] = bb_cluster
                    bb_cluster.size = len(bb_node.lines)
        logger.info("Total BB clusters: %d", bb_cluster_max_idx)

        # intra-procedural analysis
        MEG_bb = nx.DiGraph()
        for func in inter_cfg.funcs.values():
            intra_cfg = func.intra_cfg
            for bb, doms in intra_cfg.dom_dict.items():
                cluster_node = bb2cluster.get((func.name, bb.name))
                assert (
                    cluster_node is not None
                ), f"Cluster node not found for {func.name}, {bb.name}"
                for d in doms:
                    if (func.name, d.name) in bb2cluster:
                        cluster_d = bb2cluster[(func.name, d.name)]
                        MEG_bb.add_edge(cluster_node, cluster_d)
            for bb, pdoms in intra_cfg.pdom_dict.items():
                cluster_node = bb2cluster.get((func.name, bb.name))
                for pd in pdoms:
                    if (func.name, pd.name) in bb2cluster:
                        cluster_pd = bb2cluster[(func.name, pd.name)]
                        MEG_bb.add_edge(cluster_node, cluster_pd)
        MEG_intra = lift_graph(MEG_bb, newlv=2)
        logger.info("Total Intra clusters: %d", MEG_intra.number_of_nodes())

        # inter-procedural analysis
        added_call_edges = []
        for caller in inter_cfg.funcs.values():
            for callee in inter_cfg.call_dict.get(caller, set()):
                for call_site_node, line_num in inter_cfg.calls.get(
                    caller.name, {}
                ).get(callee.name, []):
                    if call_site_node is None:
                        continue
                    call_site = (caller.name, call_site_node)
                    assert (
                        callee.entry is not None
                    ), f"Callee {callee.name} has no entry point"
                    callee_entry = (callee.name, callee.entry)
                    call_site_cluster_bb = bb2cluster.get(call_site)
                    callee_entry_cluster_bb = bb2cluster.get(callee_entry)
                    if call_site_cluster_bb is None or callee_entry_cluster_bb is None:
                        continue
                    call_site_cluster_intra = call_site_cluster_bb.higher
                    callee_entry_cluster_bb = callee_entry_cluster_bb.higher
                    if (
                        call_site_cluster_intra is None
                        or callee_entry_cluster_bb is None
                    ):
                        continue
                    added_call_edges.append(
                        (call_site_cluster_intra, callee_entry_cluster_bb)
                    )
                    MEG_intra.add_edge(
                        call_site_cluster_intra, callee_entry_cluster_bb
                    )
                    # MEG_intra.add_edge(
                    #     callee_entry_cluster_bb, call_site_cluster_intra
                    # )
        MEG_inter = lift_graph(MEG_intra, newlv=3)
        logger.info("Total Inter clusters: %d", MEG_inter.number_of_nodes())

        # rollback the added edges
        for call_site_cluster_intra, callee_entry_cluster_bb in added_call_edges:
            if MEG_intra.has_edge(call_site_cluster_intra, callee_entry_cluster_bb):
                MEG_intra.remove_edge(call_site_cluster_intra, callee_entry_cluster_bb)
            # if MEG_intra.has_edge(callee_entry_cluster_bb, call_site_cluster_intra):
            #     MEG_intra.remove_edge(callee_entry_cluster_bb, call_site_cluster_intra)

        return loc2bb, MEG_intra, MEG_inter


def get_lines(intra_cfgs, func_name, bb_name) -> List[int]:
    intra_cfg = intra_cfgs[func_name]
    node = intra_cfg._get_node(bb_name)
    try:
        return node.lines or []
    except AttributeError as e:
        print(f"Error getting lines for {func_name}-{bb_name}: {e}")
        raise e


def get_file(intra_cfgs, func_name) -> str:
    intra_cfg = intra_cfgs[func_name]
    # get any node from the intra cfg to get file
    node = intra_cfg._get_node(intra_cfg.get_nodes()[0])
    try:
        return node.file
    except AttributeError as e:
        print(f"Error getting file for {func_name}: {e}")
        raise e


def build_must_execute_dict(
    inter_cfg, intra_cfgs
) -> Dict[str, Dict[str, List[str]]]:
    must_exec: Dict[str, Dict[str, Set[str]]] = {}
    for bb in sorted(inter_cfg.must_together_inter):
        func_name, bb_name = bb
        for line in get_lines(intra_cfgs, func_name, bb_name):
            key = f"{func_name}-L{line}"
            if key not in must_exec:
                must_exec[key] = {
                    "bbs": set(),
                    "intra": set(),
                    "inter": set(),
                }
            bb_str = f"{func_name}-{bb_name}"
            must_exec[key]["bbs"].add(bb_str)
            must_exec[key]["intra"].add(bb_str)
            must_exec[key]["inter"].add(bb_str)
            for bb_intra in inter_cfg.must_together_intra[bb]:
                must_exec[key]["intra"].add(f"{bb_intra[0]}-{bb_intra[1]}")
            for bb_inter in inter_cfg.must_together_inter[bb]:
                must_exec[key]["inter"].add(f"{bb_inter[0]}-{bb_inter[1]}")

    # sort lists for stable JSON
    must_exec_out: Dict[str, Dict[str, List[str]]] = {}
    for key in sorted(must_exec):
        must_exec_out[key] = {
            "bbs": sorted(must_exec[key]["bbs"]),
            "intra": sorted(must_exec[key]["intra"]),
            "inter": sorted(must_exec[key]["inter"]),
        }
    return must_exec_out


def compacter(
    must_exec_l2b: Dict[str, Dict[str, List[str]]], intra_cfgs
) -> Dict:
    # because "{func}-L{line}" -> three sets of "{func}-{bb}" is too large,
    # we will change "func" to "file", and
    # new json will first has a mapping from "file" -> "line" -> idx
    # and then a mapping from idx -> three sets of idx sets
    locs: Dict[str, Set[int]] = {}
    seen_lines: Set[str] = set()
    seen_bbs: Set[str] = set()
    for key in must_exec_l2b:
        if key not in seen_lines:
            func_name, line = key.split("-")
            file_path = get_file(intra_cfgs, func_name)
            line = int(line[1:])
            locs.setdefault(file_path, set()).add(line)
            seen_lines.add(key)
        for dict_key in ["bbs", "intra", "inter"]:
            bb_list = must_exec_l2b[key][dict_key]
            for bb in bb_list:
                if bb not in seen_bbs:
                    func_name, bb_name = bb.split("-")
                    file_path = get_file(intra_cfgs, func_name)
                    for line in get_lines(intra_cfgs, func_name, bb_name):
                        locs.setdefault(file_path, set()).add(line)
                        seen_lines.add(f"{func_name}-L{line}")
                    seen_bbs.add(bb)
    _locs: Dict[str, List[int]] = {k: sorted(v) for k, v in locs.items()}
    # sort locs's keys
    _locs = dict(sorted(_locs.items()))

    loc2idx = {}
    idx_cnt = 0
    for file_path, lines in _locs.items():
        loc2idx[file_path] = {}
        for line in lines:
            loc2idx[file_path][line] = idx_cnt
            idx_cnt += 1

    must_exec_i2i: Dict[int, List[List[int]]] = {}
    for key in must_exec_l2b:
        func_name, line = key.split("-")
        file_path = get_file(intra_cfgs, func_name)
        line = int(line[1:])
        key_idx = loc2idx[file_path][line]
        if key_idx in must_exec_i2i:
            must_lists = must_exec_i2i[key_idx]
        else:
            must_lists = [[], [], []]
        for lv_idx, dict_key in enumerate(["bbs", "intra", "inter"]):
            must_list = must_lists[lv_idx]
            bb_list = must_exec_l2b[key][dict_key]
            for bb in bb_list:
                func_name, bb_name = bb.split("-")
                file_path = get_file(intra_cfgs, func_name)
                for line in get_lines(intra_cfgs, func_name, bb_name):
                    must_list.append(loc2idx[file_path][line])
            must_lists[lv_idx] = sorted(set(must_list))
        must_exec_i2i[key_idx] = must_lists

    return {"loc2idx": loc2idx, "must_exec": must_exec_i2i}


def save_json(data: Dict[str, Any], out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    logger.info("wrote %s (%d keys)", out_path, len(data))


def save_pickle(data: Dict[str, Any], out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("wb") as f:
        pickle.dump(data, f)
    logger.info("wrote %s (%d keys)", out_path, len(data))


# --------------------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------------------


def parse_args(argv: List[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Compute must-execute sets from LLVM .ll and .dot CFGs"
    )
    p.add_argument("ll_path", type=Path, help="Path to the LLVM .ll file")
    p.add_argument(
        "dot_dir",
        type=Path,
        help="Directory containing .dot files (one per function)",
    )
    p.add_argument("out_path", type=Path, help="Path to output JSON file")
    # p.add_argument(
    #     "lv",
    #     type=str,
    #     help="Output level (either bb or line)",
    #     choices=["bb", "line"],
    # )
    # p.add_argument(
    #     "format",
    #     type=str,
    #     help="Output format (either json or pickle)",
    #     choices=["json", "pickle"],
    # )
    p.add_argument(
        "--base_path",
        type=str,
        default="/",
        help="Base path for source file locations",
    )
    p.add_argument(
        "--log-level",
        default="INFO",
        help="Logging level (DEBUG, INFO, WARNING, ...)",
    )
    return p.parse_args(argv)


def run(
    ll_path: Path,
    dot_dir: Path,
    out_path: Path,
    # lv: str,
    # _format: str,
    base_path: str,
) -> None:
    with timed("Total time"):
        debug_info_dict, block_dict = load_ll_debug_info(ll_path)
        dot_files = list_dot_files(dot_dir)
        functions = [p.name.lstrip(".").split(".dot")[0] for p in dot_files]
        dot_graphs = parse_dot_graphs(dot_files, functions, block_dict)
        enrich_nodes_with_debug(dot_graphs, debug_info_dict, base_path)
        intra_cfgs = build_intra_cfgs(dot_graphs)
        inter_cfg = build_inter_cfg(intra_cfgs)
        # compute_must_together(inter_cfg)
        loc2bb, MEG_intra, MEG_inter = compute_must_together_myself(inter_cfg)
        data = {
            "loc2bb": loc2bb,
            "MEG_intra": MEG_intra,
            "MEG_inter": MEG_inter
        }
        logger.info("Data size (bytes): %d", asizeof.asizeof(data))
        save_pickle(data, out_path.with_suffix('.pkl'))
        # result = build_must_execute_dict(inter_cfg, intra_cfgs)
        # if lv == "line":
        #     result = compacter(result, intra_cfgs)
        # if _format == "json":
        #     logger.info("result size (keys): %d", len(result))
        #     save_json(result, out_path)
        # else:
        #     # print the size of the result in memory
        #     logger.info("result size (bytes): %d", sys.getsizeof(result))
        #     save_pickle(result, out_path)


def main(argv: List[str] | None = None) -> None:
    ns = parse_args(argv)
    setup_logging(ns.log_level)

    # Resolve to absolute paths for clarity in logs
    ll_path = ns.ll_path.resolve()
    dot_dir = ns.dot_dir.resolve()
    out_path = ns.out_path.resolve()
    # _format = ns.format
    # lv = ns.lv
    base_path = ns.base_path

    logger.info("ll_path=%s", ll_path)
    logger.info("dot_dir=%s", dot_dir)
    logger.info("out_path=%s", out_path)

    if not ll_path.exists():
        raise FileNotFoundError(f".ll not found: {ll_path}")
    if not dot_dir.exists() or not dot_dir.is_dir():
        raise NotADirectoryError(f"dot dir not found: {dot_dir}")

    # run(ll_path, dot_dir, out_path, lv, _format, base_path)
    run(ll_path, dot_dir, out_path, base_path)


if __name__ == "__main__":
    main()
