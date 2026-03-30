from typing import Dict, List, Optional, Set, Tuple, TypeVar
import json
import numpy as np
from functools import reduce
from graphviz import Digraph
import time
import copy


T = TypeVar("T")
BRANCH, INTER, END = 0, 1, 2


def is_prnt(prnt: int, childs: List[int], parent_map) -> Optional[int]:
    return next((child for child in childs if prnt in parent_map[child]), None)


def normalize(lst: List[float]) -> List[float]:
    s = sum(lst)
    return [x / s for x in lst]


def random_pop(lst: List[T]) -> T:
    elem = np.random.choice(lst)
    lst.remove(elem)
    return elem


def choose_parent(idx, node_list, branches, inters, ends, parent_map):
    # sourcery skip: raise-specific-error
    if len(ends):
        prnt = random_pop(ends)
        inters.append(prnt)
    elif len(inters):
        prnt = random_pop(inters)
        branches.append(prnt)
    else:
        np.random.shuffle(branches)
        for prnt in branches:
            child = is_prnt(prnt, node_list[idx + 1 :], parent_map)
            if child is not None:
                break
        if child is None:
            raise Exception("No parent found")
        parent_map[child].remove(prnt)
    return prnt


def get_childs(parent_map, node: int):
    return {child for child in parent_map if node in parent_map[child]}


def get_ancestors(parent_map, node, visited=None):
    if visited is None:
        visited = set()
    if node in visited:
        return set()
    visited.add(node)
    ancestors = {node}
    for parent in parent_map[node]:
        ancestors.add(parent)
        ancestors.update(get_ancestors(parent_map, parent, visited))
    return ancestors


def get_descendants(parent_map, node, visited=None):
    if visited is None:
        visited = set()
    if node in visited:
        return set()
    visited.add(node)
    descendants = {node}
    for child, parents in parent_map.items():
        if node in parents:
            descendants.add(child)
            descendants.update(get_descendants(parent_map, child, visited))
    return descendants


def get_dag(num_nodes: int, prob_type: List[float]) -> Dict[int, Set[int]]:
    """
    [Basic]
    - Get a random graph with `num_nodes` nodes.
    - Each node is either a branch, an intermediate, or an end node.
    - To avoid trivial node, if a node has a single parent, it needs to be a branch.
    - There should be a single entry point.
    - There can be multiple exit points.

    [Acyclic]
    - To avoid cycles, the node can only point to nodes with a larger index.
    """
    branches, inters, ends = [], [], []
    node_list = list(range(num_nodes))
    parent_map: Dict[int, Set[int]] = {idx: set() for idx in node_list}
    for idx in node_list:
        if idx > 0 and not len(parent_map[idx]):
            prnt = choose_parent(
                idx, node_list, branches, inters, ends, parent_map
            )
            parent_map[idx].add(prnt)
        if (
            idx >= num_nodes - 2
            and len(parent_map[idx]) == 1
            and (len(get_childs(parent_map, parent_map[idx])) == 1)
        ):
            prnt = choose_parent(
                idx, node_list, branches, inters, ends, parent_map
            )
            parent_map[idx].add(prnt)
            # print("check", idx, prnt)

        if idx == num_nodes - 1:
            node_type = END
        elif idx == num_nodes - 2:
            node_type = np.random.choice(
                [INTER, END], p=normalize(prob_type[1:])
            )
        elif len(parent_map[idx]) <= 1:
            node_type = BRANCH
        else:
            node_type = np.random.choice([BRANCH, INTER, END], p=prob_type)
        # print(idx, node_type)

        if node_type == BRANCH and idx < num_nodes - 2:
            childs = np.random.choice(
                node_list[idx + 1 :], size=2, replace=False
            )
            for child in childs:
                parent_map[child].add(idx)
        elif node_type == INTER or (
            node_type == BRANCH and idx == num_nodes - 2
        ):
            child = np.random.choice(node_list[idx + 1 :])
            parent_map[child].add(idx)
            node_type = INTER

        if node_type == BRANCH:
            branches.append(idx)
        elif node_type == INTER:
            inters.append(idx)
        else:
            ends.append(idx)
        # print(parent_map)
    return parent_map


def generate_cfg(num_nodes: int) -> Dict[int, Set[int]]:
    """
    Generate a random control flow graph (CFG) with `num_nodes` nodes.
    Each node can be a branch, intermediate, or end node.
    The graph is acyclic and has a single entry point.
    """
    prob_type = [1.0, 5.0, 1.0]
    parent_map = get_dag(num_nodes, normalize(prob_type))
    return parent_map


class SimpleBN:
    def __init__(
        self,
        num_nodes: int = -1,
        prob_type: Tuple[float] = (1.0, 5.0, 1.0),
        path: str = None,
    ):
        if num_nodes == -1 and path is None:
            raise ValueError("Either num_nodes or path should be specified")
        if path is not None:
            self.load(path)
        else:
            self.num_nodes = num_nodes
            self.prob_type = normalize(prob_type)
            self.parent_map = get_dag(num_nodes, self.prob_type)
            branches = get_branches(self.parent_map)
            self.chain_prob_dict = dict(
                zip(
                    branches,
                    [
                        (np.random.randint(0, 2), np.random.random())
                        for _ in branches
                    ],
                )
            )
            self.graph = get_rev_map(self.parent_map)
            self.reach_prob_dict = None
            self.compute_reachability()
            self.dominant_dict = self.get_dominant_dict()
            self.edges = [
                (parent, child)
                for parent, childs in self.graph.items()
                for child in childs
            ]
            self.edge2idx = {edge: idx for idx, edge in enumerate(self.edges)}
            self.edgeidx2edge = dict(enumerate(self.edges))
            self.solver = self.build_path_constraints()

    def dump(self, fpath: str):
        obj = {
            "num_nodes": self.num_nodes,
            "prob_type": self.prob_type,
            "parent_map": {k: list(v) for k, v in self.parent_map.items()},
            "chain_prob_dict": self.chain_prob_dict,
            "graph": self.graph,
            "reach_prob_dict": self.reach_prob_dict,
            "dominant_dict": {
                k: list(v) for k, v in self.dominant_dict.items()
            },
            "edges": self.edges,
            "edge2idx": {str(k): v for k, v in self.edge2idx.items()},
            "edgeidx2edge": self.edgeidx2edge,
            "solver": str(self.solver),
        }
        with open(fpath, "w") as f:
            json.dump(obj, f, indent=4)

    def load(self, path: str):
        with open(path, "r") as f:
            obj = json.load(f)
        self.num_nodes = obj["num_nodes"]
        self.prob_type = obj["prob_type"]
        self.parent_map = {int(k): set(v) for k, v in obj["parent_map"].items()}
        self.chain_prob_dict = {
            int(k): v for k, v in obj["chain_prob_dict"].items()
        }
        self.graph = {int(k): v for k, v in obj["graph"].items()}
        self.reach_prob_dict = {
            int(k): v for k, v in obj["reach_prob_dict"].items()
        }
        self.dominant_dict = {
            int(k): v for k, v in obj["dominant_dict"].items()
        }
        self.edges = [tuple(edge) for edge in obj["edges"]]
        self.edge2idx = {
            tuple(int(e) for e in k.strip("()").split(", ")): v
            for k, v in obj["edge2idx"].items()
        }
        self.edgeidx2edge = {
            int(k): tuple(v) for k, v in obj["edgeidx2edge"].items()
        }
        self.solver = self.build_path_constraints()

    def draw(self) -> Digraph:
        d = Digraph()
        for node in self.graph:
            d.node(str(node), xlabel=f"{self.reach_prob_dict[node]:.2e}")
        for node, childs in self.graph.items():
            if len(childs) == 1:
                d.edge(str(node), str(childs[0]))
        for prnt_idx, (true_br, prob) in self.chain_prob_dict.items():
            childs = self.graph[prnt_idx]
            d.edge(str(prnt_idx), str(childs[true_br]), label=f"{prob:.2f}")
            d.edge(
                str(prnt_idx), str(childs[1 - true_br]), label=f"{1 - prob:.2f}"
            )
        return d

    def compute_reachability(self):
        self.reach_prob_dict = {}
        for node in range(self.num_nodes):
            if node == 0:
                self.reach_prob_dict[node] = 1
            else:
                self.reach_prob_dict[node] = 0
                for parent in self.parent_map[node]:
                    if parent not in self.chain_prob_dict:
                        self.reach_prob_dict[node] += self.reach_prob_dict[
                            parent
                        ]
                    else:
                        true_br, prob = self.chain_prob_dict[parent]
                        if self.graph[parent][true_br] == node:
                            self.reach_prob_dict[node] += (
                                self.reach_prob_dict[parent] * prob
                            )
                        else:
                            self.reach_prob_dict[node] += self.reach_prob_dict[
                                parent
                            ] * (1 - prob)

    def gen_obss(
        self,
        num_obs: int,
        start_idx: int = 0,
        context: np.ndarray = None,
        debug: bool = False,
    ) -> np.ndarray:
        if debug:
            print(f"Generating {num_obs} observations")
        start_time = time.time()
        obss = []
        for _ in range(num_obs):
            obs = [0] * len(self.edges)
            if context is not None:
                obs = context.copy()
            curr_node = start_idx
            while len(self.graph[curr_node]):
                prev_node = curr_node
                childs = self.graph[curr_node]
                if len(childs) > 1:
                    true_br, prob = self.chain_prob_dict[curr_node]
                    if np.random.random() < prob:
                        curr_node = childs[true_br]
                    else:
                        curr_node = childs[1 - true_br]
                else:
                    curr_node = childs[0]
                obs[self.edge2idx[(prev_node, curr_node)]] = 1
            obss.append(obs)
        obss = np.array(obss, dtype=np.int8)
        if debug:
            print(
                f"Generated {num_obs} observations in {time.time() - start_time:.2f}s"
            )
        return obss

    def edgecov2nodecov(self, edgecov: np.ndarray) -> np.ndarray:
        nodecov = np.zeros((edgecov.shape[0], self.num_nodes), dtype=np.int8)
        if len(edgecov):
            for edgeidx, edge in self.edgeidx2edge.items():
                nodecov[:, edge[0]] += edgecov[:, edgeidx]
                nodecov[:, edge[1]] += edgecov[:, edgeidx]
            nodecov = nodecov.astype(bool).astype(np.int8)
        return nodecov

    def get_parents(self, node: int) -> Set[int]:
        return self.parent_map[node]

    def get_children(self, node: int) -> Set[int]:
        return self.graph[node]

    def get_ancestors(self, node: int) -> Set[int]:
        visited = set()
        ancestors = set()
        queue = {node}
        while queue:
            curr_node = queue.pop()
            if curr_node in visited:
                continue
            visited.add(curr_node)
            ancestors.add(curr_node)
            queue.update(self.get_parents(curr_node))
        return ancestors

    def get_descendants(self, node: int) -> Set[int]:
        visited = set()
        descendants = set()
        queue = {node}
        while queue:
            curr_node = queue.pop()
            if curr_node in visited:
                continue
            visited.add(curr_node)
            descendants.add(curr_node)
            queue.update(self.get_children(curr_node))
        return descendants

    def cf_simulate(
        self,
        num_obs: int,
        cf_idx: int,
        pred_idx: int,
        orig_obss: np.ndarray,
        weights: np.ndarray,
    ):
        raise Exception("Not updated after node obs -> edge obs change")
        # choosing random num_obs observations from orig_obss
        norm_weight = normalize(weights)
        random_idxs = np.random.choice(
            len(orig_obss), num_obs, replace=True, p=norm_weight
        )
        contexts = orig_obss[random_idxs].copy()
        # if context is one dimensional, make it two dimensional
        if len(contexts.shape) == 1:
            contexts = contexts.reshape(-1, 1)
        contexts[:, pred_idx:] = 0
        cf_obss = [
            self.gen_obss(1, start_idx=cf_idx, context=context).reshape(-1)
            for context in contexts
        ]
        return np.array(cf_obss)

    def get_dominant_dict(self) -> Dict[int, Set[int]]:
        dominant_dict = {0: {0}}
        for node in range(1, self.num_nodes):
            dominant_dict[node] = set(range(self.num_nodes))
        while True:
            prev_dict = copy.deepcopy(dominant_dict)
            for node in range(1, self.num_nodes):
                parents = list(self.get_parents(node))
                intersect_parent = reduce(
                    set.intersection,
                    [dominant_dict[p] for p in parents],
                    dominant_dict[parents[0]],
                )
                dominant_dict[node] = {node} | intersect_parent
            stop_flag = all(
                dominant_dict[node] == prev_dict[node]
                for node in range(1, self.num_nodes)
            )
            if stop_flag:
                break
        return dominant_dict

    def is_dominated(self, node1: int, node2: int) -> bool:
        """
        check node1 dominates node2
        """
        return node1 in self.dominant_dict[node2]
