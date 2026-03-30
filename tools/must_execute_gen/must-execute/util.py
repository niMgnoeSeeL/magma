import os
import re
import pydot
from typing import Dict, List, Tuple, Set, Any, Optional

from strrpy.graph import (
    BBNode,
    IntraCFG,
    NodeType,
    NodeCallType,
    NodePosType,
    InterCFG,
)


def parse_ll(ll_path: str) -> Tuple[Dict[int, str], Dict[str, Dict[int, str]]]:
    with open(ll_path, encoding="utf-8") as f:
        lines = f.readlines()

    # --- parse DI metadata (multi-line safe) ---
    di: Dict[int, str] = {}
    meta_start = re.compile(r"^\s*!(\d+)\s*=\s*(.*)$")
    cur_id, buf = None, []
    for ln in lines:
        m = meta_start.match(ln)
        if m:
            if cur_id is not None:
                di[cur_id] = "".join(buf).rstrip()
            cur_id = int(m.group(1))
            buf = [m.group(2)]
        elif cur_id is not None:
            buf.append(ln)
    if cur_id is not None:
        di[cur_id] = "".join(buf).rstrip()

    # --- parse functions and basic blocks ---
    func_pat = re.compile(r'^\s*define\b.*@(?P<name>"[^"]+"|[^(\s]+)\s*\(')
    label_pat = re.compile(r"^\s*([A-Za-z$._][A-Za-z$._0-9-]*|\d+):\s*(;.*)?$")

    i, n = 0, len(lines)
    _blocks_dict: Dict[str, List[str]] = {}

    while i < n:
        m = func_pat.match(lines[i])
        if not m:
            i += 1
            continue
        fname = m.group("name").strip('"')

        # find opening '{'
        while i < n and "{" not in lines[i]:
            i += 1
        i += 1  # move past line with '{'

        # collect until matching '}' at column start (rough but works)
        body = []
        brace_depth = 1
        while i < n and brace_depth > 0:
            line = lines[i]
            if "{" in line:
                brace_depth += line.count("{")
            if "}" in line:
                brace_depth -= line.count("}")
                if brace_depth == 0:
                    break
            body.append(line)
            i += 1
        i += 1  # skip the closing '}'

        # split body into basic blocks by labels
        blocks: List[str] = []
        cur = []
        for ln in body:
            if label_pat.match(ln):
                if cur:
                    blocks.append("".join(cur))
                    cur = [ln]
                else:
                    cur = [ln]
            else:
                cur.append(ln)
        if cur:
            blocks.append("".join(cur))

        _blocks_dict[fname] = blocks

    blocks_dict = {}

    for fname, blocks in _blocks_dict.items():
        # for each basic block,
        # 1.  get the basic block id (except the first basic block, which has
        #                             no label <- assign 0 instead)
        #     the block id is negative if the block has "No predecessors!"
        #     comment
        # 2.  strip leading/trailing empty lines
        block_dict_fn = {}
        for i, blk in enumerate(blocks):
            bb_label_m = re.match(r"^\s*(\d+):", blk)
            if i == 0:
                # check it does not start with "\d+:"
                assert not bb_label_m, "첫 번째 기본 블록에 레이블이 있습니다."
                blk_id = 0
            else:
                assert bb_label_m, "기본 블록에 레이블이 없습니다."
                blk_id = int(bb_label_m.group(1))
                # check if this is a block with "No predecessors!" comment
                first_line = blk.splitlines()[0]
                if "No predecessors!" in first_line:
                    blk_id = -blk_id
                # remove the first line (the label line)
                blk = "\n".join(blk.splitlines()[1:])
            blk = "\n".join([l.strip() for l in blk.splitlines()])
            block_dict_fn[blk_id] = blk
        blocks_dict[fname] = block_dict_fn

    return di, blocks_dict


DIFILE_PAT = re.compile(
    r"!DIFile\(filename:\s\"(.+)\",\sdirectory:\s\"(.*)\"\)"
)
DILexicalBlock_PAT = re.compile(
    r"distinct\s!DILexicalBlock\(scope:\s!(\d+),\sfile:\s!(\d+),\sline:\s(\d+), column:\s(\d+)\)"
)
DILocation_PAT = re.compile(
    r"!DILocation\(line:\s(\d+)(,\scolumn:\s(\d+))?,\sscope:\s!(\d+)\)"
)
DISubprogram_PAT = re.compile(
    r"distinct\s!DISubprogram\(name:\s\"(.+)\",\sscope:\s!(\d+),\sfile:\s!(\d+),\sline:\s(\d+),\stype:\s!(\d+),\sscopeLine:\s(\d+)(,\sflags:\s(\w+))?(,\sspFlags:\s(\w+),)?\sunit:\s!(\d+)(\,\sretainedNodes:\s!(\d+))?\)"
)
DISubroutineType_PAT = re.compile(r"!DISubroutineType\(types:\s!(\d+)\)")
DILocalVariable_PAT = re.compile(
    r"!DILocalVariable\(name:\s\"([\w\d]+)\"(,\sarg:\s(\d+))?,\sscope:\s!(\d+),\sfile:\s!(\d+),\sline:\s(\d+),\stype:\s!(\d+)\)"
)
DIEnumerator_PAT = re.compile(
    r"!DIEnumerator\(name:\s\"([\w\d]+)\",\svalue:\s(\d+)\)"
)
DISeq_PAT = re.compile(r"!\{(!(\d+)(,\s!(\d+))*)?\}")
DIString_PAT = re.compile(r"!\{(!\"(.*)\")\}")


def get_loc_of_debug_id(
    debug_info_dict: Dict[int, str],
    debug_id: int,
    debug2loc: Dict[int, Tuple[str, Optional[int]]],
) -> Tuple[str, Optional[int]]:
    """
    Return the file and the list of lines associated with the debug ID.
    Update `debug2loc` with the debug ID and its location for caching.
    """
    # print(f"Getting location of debug ID {debug_id}")
    if debug_id in debug2loc:
        return debug2loc[debug_id]

    if debug_id not in debug_info_dict:
        raise ValueError(f"Debug ID {debug_id} not found in debug info.")

    debug_info = debug_info_dict[debug_id]
    # if it starts with !DIFile, extract filename
    m = DIFILE_PAT.search(debug_info)
    if m:
        filename = m.group(1)
        if filename.endswith(".y"):
            print(f"Yacc file found: {filename}; skipping.")
            debug2loc[debug_id] = ("", None)
            return ("", None)
        directory = m.group(2)
        filename = os.path.join(directory, filename) if directory else filename
        filename = os.path.normpath(filename)
        loc = (filename, None)
        debug2loc[debug_id] = loc
        print(f"DIFile found: {debug_id} -> {loc}")
        return loc
    else:
        filename, line = "", None
        # check if line:\s(\d+) exists in the debug info
        if "line:" in debug_info:
            m = re.search(r"line:\s*(\d+)", debug_info)
            assert m, f"line: not found in debug info: {debug_info}"
            line = int(m.group(1))
        else:
            line = None
        # check if scope:\s!(\d+) exists in the debug info
        if "DISubprogram" in debug_info and "file:" in debug_info:
            m = re.search(r"file:\s*!(\d+)", debug_info)
            if m:
                file_id = int(m.group(1))
                # print(f"  {debug_id=} has file ID: {file_id}")
                filename, _ = get_loc_of_debug_id(
                    debug_info_dict, file_id, debug2loc
                )
                # print(f"  filename from file: {filename}")
        if filename == "" and "scope:" in debug_info:
            m = re.search(r"scope:\s*!(\d+)", debug_info)
            if m:
                scope_id = int(m.group(1))
                # print(f"  {debug_id=} has scope ID: {scope_id}")
                filename, _ = get_loc_of_debug_id(
                    debug_info_dict, scope_id, debug2loc
                )
                # print(f"  filename from scope: {filename}")
        # check if file:\s!(\d+) exists in the debug info
        if filename == "" and "file:" in debug_info:
            m = re.search(r"file:\s*!(\d+)", debug_info)
            if m:
                file_id = int(m.group(1))
                # print(f"  {debug_id=} has file ID: {file_id}")
                filename, _ = get_loc_of_debug_id(
                    debug_info_dict, file_id, debug2loc
                )
                # print(f"  filename from file: {filename}")
        try:
            if line is not None and line > 0:
                loc = (filename, line)
            else:
                loc = (filename, None)
        except UnboundLocalError as e:
            print(f"debug_info: {debug_info}")
            raise e
        debug2loc[debug_id] = loc
        return loc


# ---------- regexes ----------

# call/invoke/callbr, 선택적 SSA 할당/속성 허용, direct callee(@name 또는 "quoted")
CALL_PAT = re.compile(
    r'^\s*(?:[%@](?:"[^"]+"|[A-Za-z$._][\w$.-]*|\d+)\s*=\s*)?\s*'  # 선택적 SSA 대입: %41 =  / %tmp =  / %"weird" =
    r"(?:tail|musttail|notail\s+)?\s*"  # 선택적 tail 속성
    r"(?:\w+\s+)*?"  # 선택적 호출 속성/호출규약/반환타입 등
    r"(?:call|invoke|callbr)\b[^@]*@"  # call 계열 opcode 후 @까지
    r'(?P<name>"[^"]+"|[A-Za-z$._][\w$.-]*)\s*\(',  # 피호출자 이름 캡처
    re.MULTILINE,
)
# indirect callee: %fp(...) — @가 아닌 %레지스터를 캡처
# indirect call은 callee 이름을 알 수 없으므로 우선 skip.
# INDIRECT_CALL_PAT = re.compile(
#     ...
#     re.MULTILINE,
# )

DBG_PAT = re.compile(r"!dbg\s*!([0-9]+)")

# ---------- helpers ----------


def unescape_label(s: str) -> str:
    s = s.strip('"')
    return (
        s.replace("\\l", "\n")
        .replace("\\\\", "\\")
        .replace('\\"', '"')
        .replace("\\{", "{")
        .replace("\\}", "}")
        .replace("\\<", "<")
        .replace("\\>", ">")
    )


def split_record(label: str) -> List[str]:
    """Top-level '|' 기준으로만 쪼갬 (중첩 {…} 내부의 '|'는 무시)."""
    parts, cur, depth = [], [], 0
    for ch in label:
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        if ch == "|" and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    if cur:
        parts.append("".join(cur))
    return parts


def parse_node_label(
    label: str,
) -> Tuple[int, str, bool, Set[str], Set[int]]:
    """
    Returns:
      bb_label: str
      body: str
      is_branch: bool
      callees: List[Dict]  ({kind: direct|indirect, name: str, op: call|invoke|callbr})
      dbg_ids: Set[int]
    """
    L = unescape_label(label)
    assert L.startswith("{") and L.endswith("}")
    inner = L[1:-1]
    parts = split_record(inner)

    header_and_maybe_body = parts[0]
    lines0 = header_and_maybe_body.splitlines()
    assert len(lines0) >= 1, "노드 레이블이 비어 있습니다."

    header_line = lines0[0].strip()
    m = re.match(r"^\s*%?(-?\d+)\s*:", header_line)
    assert m, "기본 블록 헤더에서 레이블을 찾을 수 없습니다."
    bb_label = int(m.group(1))

    # 포트 유무 판단 (분기 노드인지)
    has_ports = parts[-1].strip().startswith("{<")

    # 본문 조립: 첫 파트의 헤더 다음 줄들 + (있다면) 중간 파트들
    rest_first = "\n".join(lines0[1:]).strip()
    middle_parts = parts[1:-1] if has_ports else parts[1:]

    body_chunks: List[str] = []
    if rest_first:
        body_chunks.append(rest_first)
    for p in middle_parts:
        if p.strip():
            body_chunks.append(p)

    assert body_chunks, "노드 레이블에 본문이 없습니다."
    body = "\n".join(body_chunks).replace("\n...", "").strip()

    # calls
    callees: Set[str] = set()
    for m in CALL_PAT.finditer(body):
        name = m.group("name").strip('"')
        if name.startswith("llvm."):  # 스킵: intrinsic/dbg
            continue
        callees.add(name)

    dbg_ids: Set[int] = {int(x) for x in DBG_PAT.findall(body)}

    return bb_label, body, has_ports, callees, dbg_ids


# ---------- main ----------


def parse_cfg_dot(
    dot_path: str, functions: List[str], block_dict_ll: Dict[int, str]
) -> Dict[str, Any]:
    """
    LLVM `opt -dot-cfg` DOT 파일을 파싱해서 구조화된 CFG 정보를 반환.
    반환 형태:
      {
        "function": <함수명 또는 None>,
        "nodes": {
          <node_id>: {
            "bb_label": str,
            "body": str,
            "is_branch": bool,
            "dbg_ids": Set[int],
            "calls": List[Dict],
          }, ...
        },
        "edges": List[(src_node, src_port_or_None, dst_node)],
        "entry": Set[str],
        "exit": Set[str],
      }
    - `functions`는 이 DOT 파일에 포함된 함수 목록. interCFG 구성 시 고려할 함수들.
    - `block_dict_ll`이 주어지면, 각 노드의 `body`를 LL 기본 블록 내용으로 대체.
       (단, 첫 번째 기본 블록(레이블 없음)은 `block_dict_ll[0]`으로 대체.)
       `block_dict_ll`이 비어 있으면 대체하지 않음.
    """
    graphs = pydot.graph_from_dot_file(dot_path)
    assert graphs and len(graphs) == 1, "DOT에 그래프가 1개라고 가정합니다."
    g = graphs[0]

    # 함수 이름: digraph 이름과 label 둘 중 하나에서 추출 (둘 다 같은 포맷)
    def _pull_func_name(txt: Optional[str]) -> Optional[str]:
        if not txt:
            return None
        txt = txt.strip('"')
        m = re.search(r"CFG for '(.+)' function", txt)
        return m.group(1) if m else None

    func_name = _pull_func_name(g.get_name()) or _pull_func_name(g.get("label"))

    # 노드
    nodes_out: Dict[str, Dict[str, Any]] = {}
    for node in g.get_nodes():
        nid = node.get_name()
        if nid in ('"\\n"', "graph", "node", "edge"):
            continue
        label = node.get_attributes().get("label")
        if not label:
            continue
        bb_label, body, is_branch, callees, dbg_ids = parse_node_label(label)
        callees = {callee for callee in callees if callee in functions}
        nodes_out[nid] = {
            "bb_label": bb_label,
            "body": body,
            "is_branch": is_branch,
            "dbg_ids": dbg_ids,
            "calls": callees,
        }
    drop_no_predecessors = set()
    if block_dict_ll:
        bb_labels = sorted([v["bb_label"] for v in nodes_out.values()])
        replace_with_ll = True
        if len(bb_labels) != len(block_dict_ll):
            print(
                f"WARNING: 기본 블록 개수가 일치하지 않습니다. ({len(bb_labels)} != {len(block_dict_ll)})"
            )
            replace_with_ll = False
        block_dict_ll_keys = sorted(block_dict_ll.keys())
        block_dict_ll_keys.remove(0)  # remove the zero key
        # change negative keys (No predecessors!) to positive for comparison
        block_dict_ll_keys = [abs(k) for k in block_dict_ll_keys]
        if set(bb_labels[1:]) != set(block_dict_ll_keys):
            print("WARNING: 기본 블록 레이블이 일치하지 않습니다.")
            print(f"  {bb_labels=}")
            print(f"  {block_dict_ll_keys=}")
            replace_with_ll = False
        if replace_with_ll:
            drop_no_predecessors = set()
            for nid, node_info in nodes_out.items():
                bb_label = node_info["bb_label"]
                if bb_label in block_dict_ll:
                    new_body = block_dict_ll[bb_label]
                elif -bb_label in block_dict_ll:
                    # it is a block with "No predecessors!" comment
                    drop_no_predecessors.add(nid)
                    continue
                else:
                    new_body = block_dict_ll[0]
                node_info["body"] = new_body
                node_info["dbg_ids"] = {
                    int(x) for x in DBG_PAT.findall(node_info["body"])
                }
            if drop_no_predecessors:
                print(
                    f"INFO: 'No predecessors!' 기본 블록 {len(drop_no_predecessors)}개를 제거합니다."
                )
                for nid in drop_no_predecessors:
                    print(
                        f"  Dropping node {nid} with bb_label {nodes_out[nid]['bb_label']}"
                    )
                    nodes_out.pop(nid)
                # also delete nodes whose only predecessor is this node
                edges_to_check = [
                    e for e in g.get_edges() if e.get_source() == nid
                ]
                for e in edges_to_check:
                    dst = e.get_destination()
                    # check if dst has other predecessors
                    other_preds = [
                        ee
                        for ee in g.get_edges()
                        if ee.get_destination() == dst
                        and ee.get_source() != nid
                        and ee.get_source() not in drop_no_predecessors
                    ]
                    if not other_preds:
                        if dst in nodes_out:
                            print(
                                f"  Dropping node {dst} whose only predecessor is {nid}"
                            )
                            nodes_out.pop(dst)
                            drop_no_predecessors.add(dst)

    # 엣지 (src의 포트 s0/s1 같은 것도 보존)
    edges_out: List[Tuple[str, Optional[str], str]] = []
    for e in g.get_edges():
        src = e.get_source()
        if src in drop_no_predecessors:
            continue
        dst = e.get_destination()
        if ":" in src:
            src_node, src_port = src.split(":", 1)
        else:
            src_node, src_port = src, None
        dst_node = dst.split(":", 1)[0]
        edges_out.append((src_node, src_port, dst_node))

    # entry / exit 계산
    all_nodes = set(nodes_out.keys())
    out_nodes = {s for (s, _, _) in edges_out}
    in_nodes = {d for (_, _, d) in edges_out}
    entry_candidates = [n for n in all_nodes if n not in in_nodes]
    exit_candidates = [n for n in all_nodes if n not in out_nodes]
    if len(entry_candidates) == 0:
        raise ValueError("진입 노드 후보가 없습니다.")
    if len(exit_candidates) == 0:
        raise ValueError("진출 노드 후보가 없습니다.")
    if len(entry_candidates) > 1:
        print(
            f"WARNING: 진입 노드 후보가 2개 이상입니다. (function: {func_name})"
        )
        print(f"  {entry_candidates=}")
    entry = set(entry_candidates)
    exit = set(exit_candidates)

    return {
        "function": func_name,
        "nodes": nodes_out,
        "edges": edges_out,
        "entry": entry,
        "exit": exit,
    }


class LLVMNode(BBNode):
    llvmid: str
    file: str
    lines: Tuple[int]


def dot2intraCFG(
    dot_graph_fn: Dict[str, Any],
) -> IntraCFG:
    """
    Convert the parsed DOT graph of a function into an IntraCFG object.
    """
    # Identify all branch nodes
    branchs = set()
    for node_llvmid in dot_graph_fn["nodes"]:
        edges_out = [
            edge for edge in dot_graph_fn["edges"] if edge[0] == node_llvmid
        ]
        if len(edges_out) > 1:
            branchs.add(node_llvmid)
    # print(f"Branch nodes: {branchs=} (total {len(branchs)})")

    cfg = IntraCFG()

    llvmid2nodename: Dict[str, str] = {}

    for node_llvmid in dot_graph_fn["nodes"]:
        node_info = dot_graph_fn["nodes"][node_llvmid]
        bb_label = node_info["bb_label"]
        node_name = f"B{bb_label}"
        llvmid2nodename[node_llvmid] = node_name
        lines = tuple(node_info["lines"])
        length = len(lines)
        file = node_info["file"]
        node_type = (
            NodeType.BRANCH if node_llvmid in branchs else NodeType.NON_BRANCH
        )
        callees = node_info["calls"]
        call_type = (
            NodeCallType.CALL if len(callees) > 0 else NodeCallType.NON_CALL
        )
        # pos_type can be handled later by calling self.identify_entry_exit()
        pos_type = NodePosType.MID

        node = LLVMNode(
            name=node_name,
            length=length,
            node_type=node_type,
            call_type=call_type,
            pos_type=pos_type,
        )
        node.llvmid = node_llvmid
        node.file = file
        node.lines = lines

        cfg.add_node(node, -1)

        # for now, set all calls are happening at all lines of the node
        for line in lines:
            for callee in callees:
                cfg.set_call(node, line, callee)

    for edge in dot_graph_fn["edges"]:
        src, src_typ, dst = edge
        try:
            src_node_name = llvmid2nodename[src]
        except KeyError as e:
            print(
                f"{src=} is not in llvmid2nodename; probably removed because it has no predecessors. check function 'parse_cfg_dot.'"
            )
            continue
        src_node = cfg._get_node(src_node_name)
        try:
            dst_node_name = llvmid2nodename[dst]
        except KeyError as e:
            print(
                f"{dst=} is not in llvmid2nodename; probably removed because it has no predecessors. check function 'parse_cfg_dot.'"
            )
            continue
        dst_node = cfg._get_node(dst_node_name)
        cfg.add_edge(src_node, dst_node)

    cfg.identify_entry_exit()
    return cfg


def get_interCFG(
    intra_cfgs: Dict[str, IntraCFG],
    init_func_name: Optional[str] = None,
) -> InterCFG:
    if init_func_name is not None:
        assert init_func_name in intra_cfgs, f"No main function found"
    # construct calls dict
    # calls: caller -> callee -> [(calling node name, line number)]
    calls: Dict[str, Dict[str, List[Tuple[str, int]]]] = {}
    for func_name in intra_cfgs:
        for node_name in intra_cfgs[func_name].nodes:
            node = intra_cfgs[func_name]._get_node(node_name)
            if len(node.calls):
                # choose the smallest line number as the calling line
                calling_line = min(node.lines) if node.lines else -1
                assert (
                    calling_line > 0
                ), f"No line info for call node {node.name} in function {func_name}"
                if func_name not in calls:
                    calls[func_name] = {}
                callees = node.calls[calling_line]
                for callee in callees:
                    if callee not in calls[func_name]:
                        calls[func_name][callee] = []
                    calls[func_name][callee].append((node.name, calling_line))
    call_dict_str: Dict[str, Set[str]] = {}
    for caller in calls:
        for callee in calls[caller]:
            # print(f"Call: {caller} -> {callee}, {calls[caller][callee]=}")
            if caller not in call_dict_str:
                call_dict_str[caller] = set()
            call_dict_str[caller].add(callee)
    # print(f"{call_dict_str=}")

    inter_cfg = InterCFG()
    inter_cfg.init_func = init_func_name
    for func_name in intra_cfgs:
        func_node = inter_cfg.add_node(func_name)
        func_node.intra_cfg = intra_cfgs[func_name]
        func_node.setup_entry_exit()
    for caller_name in call_dict_str:
        caller_node = inter_cfg._get_node(caller_name)
        assert caller_node is not None
        for callee_name in call_dict_str[caller_name]:
            callee_node = inter_cfg._get_node(callee_name)
            assert callee_node is not None, f"No callee node for {callee_name}"
            inter_cfg.add_edge(caller_node, callee_node)
    inter_cfg.calls = calls

    return inter_cfg
