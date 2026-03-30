from __future__ import annotations
from enum import Enum
from typing import (
    Dict,
    Generic,
    List,
    Optional,
    Set,
    Tuple,
    TypeVar,
    cast,
)
import graphviz as gv
import numpy as np
import logging
import pickle

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)
handler = logging.StreamHandler()
formatter = logging.Formatter(
    "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
handler.setFormatter(formatter)
logger.addHandler(handler)


class NodeType(Enum):
    BRANCH = "BRANCH"
    NON_BRANCH = "NON_BRANCH"


class NodeCallType(Enum):
    CALL = "CALL"
    NON_CALL = "NON_CALL"


class NodePosType(Enum):
    ENTRY = "ENTRY"
    EXIT = "EXIT"
    MID = "MID"


class Node:
    def __init__(
        self,
        name: str,
    ):
        self.name: str = name
        self.children: Set["Node"] = set()
        self.parents: Set["Node"] = set()

    def add_child(self, child: "Node"):
        self.children.add(child)
        child.parents.add(self)
        assert child in self.children, "Child not added correctly"
        assert self in child.parents, "Parent not added correctly"

    def add_parent(self, parent: "Node"):
        parent.add_child(self)
        assert self in parent.children, "Parent not added correctly"
        assert parent in self.parents, "Child not added correctly"

    def remove_child(self, child: "Node"):
        if child in self.children:
            self.children.remove(child)
            child.parents.remove(self)
        assert child not in self.children, "Child not removed correctly"
        assert self not in child.parents, "Parent not removed correctly"

    def remove_parent(self, parent: "Node"):
        if parent in self.parents:
            parent.remove_child(self)
        assert parent not in self.parents, "Parent not removed correctly"
        assert self not in parent.children, "Child not removed correctly"

    def __repr__(self):
        return f"Node({self.name})"


T = TypeVar("T", bound=Node)


class Graph(Generic[T]):
    def __init__(self):
        self.nodes: Dict[str, T] = {}
        self.edge_dict: Dict[T, Set[T]] = {}
        self.dom_dict: Dict[T, Set[T]] = {}
        self.pdom_dict: Dict[T, Set[T]] = {}

    def make_node(
        self,
        name: str,
    ) -> T:
        return Node(name)  # type: ignore

    def add_node(
        self,
        node: T | str,
    ) -> T:
        if isinstance(node, str):
            node = self.make_node(node)
        if node.name in self.nodes:
            raise ValueError(f"Node with name {node.name} already exists")
        self.nodes[node.name] = node
        self.edge_dict[node] = set()
        return node

    def add_edge(self, parent: T, child: T):
        if parent not in self.nodes.values():
            self.add_node(parent)
        if child not in self.nodes.values():
            self.add_node(child)
        parent.add_child(child)
        self.edge_dict[parent].add(child)
        assert parent in self.edge_dict, "Parent not in edge_dict"
        assert child in self.edge_dict[parent], "Edge not added correctly"
        assert child in parent.children, "Child not added correctly"
        assert parent in child.parents, "Parent not added correctly"

    def remove_edge(
        self,
        parent: T | str,  # pyright: ignore[reportRedeclaration]
        child: T | str,  # pyright: ignore[reportRedeclaration]
    ):
        if isinstance(parent, str):
            parent: T | None = self._get_node(parent)
        if isinstance(child, str):
            child: T | None = self._get_node(child)
        if parent is None or child is None:
            raise ValueError("Parent or child node not found in graph")
        if (
            parent not in self.nodes.values()
            or child not in self.nodes.values()
        ):
            raise ValueError("Parent or child node not found in graph")
        if child not in self.edge_dict.get(parent, set()):
            raise ValueError(
                f"Edge from {parent.name} to {child.name} does not exist"
            )
        parent.remove_child(child)
        self.edge_dict[parent].remove(child)
        assert child not in self.edge_dict[parent], "Edge not removed correctly"
        assert child not in parent.children, "Child not removed correctly"
        assert parent not in child.parents, "Parent not removed correctly"

    def get_nodes(self) -> List[str]:
        return list(self.nodes.keys())

    def _get_node(self, name: str) -> Optional[T]:
        return self.nodes.get(name)

    def get_edges(self) -> List[Tuple[T, T]]:
        edges = []
        for parent, children in self.edge_dict.items():
            for child in children:
                edges.append((parent, child))
        return edges

    def get_start_nodes(self) -> Set[str]:
        return {
            nodename
            for nodename, node in self.nodes.items()
            if not node.parents
        }

    def get_end_nodes(self) -> Set[str]:
        return {
            nodename
            for nodename, node in self.nodes.items()
            if not node.children
        }

    @staticmethod
    def _compute_dominators(
        nodes: List[T], edges: Dict[T, Set[T]], start_nodes: Set[T]
    ) -> Dict[T, Set[T]]:
        assert len(start_nodes) > 0, "At least one start node is required"
        if len(start_nodes) == 1:
            start_node = next(iter(start_nodes))
        else:
            # create a virtual start node that connects to all start nodes
            nodes = nodes.copy()
            edges = {node: children.copy() for node, children in edges.items()}
            start_node = cast(T, Node("virtual_start"))
            nodes.append(start_node)
            edges[start_node] = set(start_nodes)
            for sn in start_nodes:
                if sn not in edges:
                    edges[sn] = set()
                edges[sn].add(start_node)
        dom: Dict[T, Set[T]] = {node: set(nodes) for node in nodes}
        dom[start_node] = {start_node}
        changed = True
        while changed:
            changed = False
            for node in nodes:
                if node == start_node:
                    continue
                new_dom = set(nodes)
                for pred in [n for n in nodes if node in edges.get(n, set())]:
                    new_dom &= dom[pred]
                new_dom.add(node)
                if new_dom != dom[node]:
                    dom[node] = new_dom
                    changed = True
        if len(start_nodes) > 1:
            # remove the virtual start node from the result
            for node in nodes:
                if start_node in dom[node]:
                    dom[node].remove(start_node)
            dom.pop(start_node)
        return dom

    def compute_dominator(self):
        self.dom_dict = self._compute_dominators(
            list(self.nodes.values()),
            self.edge_dict,
            {self.nodes[nodename] for nodename in self.get_start_nodes()},
        )

    def get_dominators(
        self, node: T | str  # pyright: ignore[reportRedeclaration]
    ) -> Set[str]:
        if isinstance(node, str):
            node: T | None = self._get_node(node)
        if node is None:
            raise ValueError(f"Node {node} not found in graph")
        if not self.dom_dict:
            self.compute_dominator()
        return {n.name for n in self.dom_dict.get(node, set())}

    def get_idom(
        self, node: T | str  # pyright: ignore[reportRedeclaration]
    ) -> Optional[str]:
        if isinstance(node, str):
            node: T | None = self._get_node(node)
        if node is None:
            raise ValueError(f"Node {node} not found in graph")
        if not self.dom_dict:
            self.compute_dominator()
        dominators = self.dom_dict.get(node, set()) - {node}
        if not dominators:
            return None
        idom = None
        for d in dominators:
            if all(
                d not in self.dom_dict.get(other, set())
                for other in dominators
                if other != d
            ):
                idom = d
                break
        return idom.name if idom else None

    def compute_post_dominator(self):
        reversed_edges = {node: set() for node in self.nodes.values()}
        for parent, children in self.edge_dict.items():
            for child in children:
                reversed_edges[child].add(parent)
        self.pdom_dict = self._compute_dominators(
            list(self.nodes.values()),
            reversed_edges,
            {self.nodes[nodename] for nodename in self.get_end_nodes()},
        )

    def get_post_dominators(
        self, node: T | str  # pyright: ignore[reportRedeclaration]
    ) -> Set[str]:
        if isinstance(node, str):
            node: T | None = self._get_node(node)
        if node is None:
            raise ValueError(f"Node {node} not found in graph")
        if not self.pdom_dict:
            self.compute_post_dominator()
        return {n.name for n in self.pdom_dict.get(node, set())}

    def get_ipdom(
        self, node: T | str  # pyright: ignore[reportRedeclaration]
    ) -> Optional[str]:
        if isinstance(node, str):
            node: T | None = self._get_node(node)
        if node is None:
            raise ValueError(f"Node {node} not found in graph")
        if not self.pdom_dict:
            self.compute_post_dominator()
        post_dominators = self.pdom_dict.get(node, set()) - {node}
        if not post_dominators:
            return None
        ipdom = None
        for d in post_dominators:
            if all(
                d not in self.pdom_dict.get(other, set())
                for other in post_dominators
                if other != d
            ):
                ipdom = d
                break
        return ipdom.name if ipdom else None

    def draw(self, node2color: List[T | str] = None) -> gv.Digraph:
        dot = gv.Digraph(format="png")
        for node in self.nodes.values():
            dot.node(node.name, label=node.name)
        for parent, children in self.edge_dict.items():
            for child in children:
                dot.edge(parent.name, child.name)
        if node2color:
            for node in node2color:
                if isinstance(node, str):
                    node = self._get_node(node)
                if node and node.name in dot.node_attr:
                    dot.node(node.name, color="red", style="filled")
        return dot


class BBNode(Node):
    def __init__(
        self,
        name: str,
        length: int,
        node_type: NodeType = NodeType.NON_BRANCH,
        call_type: NodeCallType = NodeCallType.NON_CALL,
        pos_type: NodePosType = NodePosType.MID,
    ):
        super().__init__(name)
        self.length: int = length
        self.type: NodeType = node_type
        self.call_type: NodeCallType = call_type
        self.pos_type: NodePosType = pos_type
        self.calls: Dict[int, Set[str]] = (
            {}
        )  # line number -> callee function names

    def assign_prob(self, probs: Dict["Node", float]):
        assert len(self.children) == len(probs), "Probability length mismatch"
        assert all(
            child in self.children for child in probs.keys()
        ), "Probabilities must be assigned to existing children"
        assert np.isclose(
            sum(probs.values()), 1.0
        ), "Probabilities must sum to 1"
        self.probs = probs

    def assign_random_prob(self):
        if not self.children:
            return
        random_probs = np.random.rand(len(self.children))
        random_probs /= random_probs.sum()
        self.probs = {
            child: prob for child, prob in zip(self.children, random_probs)
        }

    def get_next_branch(self) -> Optional["Node"]:
        if not self.children:
            return None
        children = list(self.children)
        if len(children) == 1:
            return children[0]
        else:
            if not hasattr(self, "probs"):
                raise ValueError("Probabilities not assigned to branches")
            probs = [self.probs[child] for child in children]
            rand_idx = np.random.choice(range(len(children)), p=probs)
            return children[rand_idx]

    def __repr__(self):
        return f"BBNode({self.name}, {self.type}, {self.call_type}, {self.pos_type})"


class IntraCFG(Graph[BBNode]):
    def __init__(self):
        super().__init__()

    def make_node(
        self,
        name: str,
        length: int,
        node_type: NodeType = NodeType.NON_BRANCH,
        call_type: NodeCallType = NodeCallType.NON_CALL,
        pos_type: NodePosType = NodePosType.MID,
    ) -> BBNode:
        return BBNode(name, length, node_type, call_type, pos_type)

    def add_node(
        self,
        node: BBNode | str,
        length: int = -1,
        node_type: NodeType = NodeType.NON_BRANCH,
        call_type: NodeCallType = NodeCallType.NON_CALL,
        pos_type: NodePosType = NodePosType.MID,
    ) -> BBNode:
        if isinstance(node, str):
            node = self.make_node(node, length, node_type, call_type, pos_type)
        if node.name in self.nodes:
            raise ValueError(f"Node with name {node.name} already exists")
        self.nodes[node.name] = node
        self.edge_dict[node] = set()
        return node

    def set_node_type(
        self,
        node: BBNode | str,  # pyright: ignore[reportRedeclaration]
        node_type: NodeType | NodeCallType | NodePosType,
    ):
        if isinstance(node, str):
            node: BBNode | None = self._get_node(node)
        if node is None:
            raise ValueError(f"Node {node} not found in graph")
        if isinstance(node_type, NodeType):
            node.type = node_type
        elif isinstance(node_type, NodeCallType):
            node.call_type = node_type
        elif isinstance(node_type, NodePosType):
            node.pos_type = node_type
        else:
            raise ValueError(
                "node_type must be an instance of NodeType, NodeCallType, or NodePosType"
            )
        assert (
            node.type == node_type
            or node.call_type == node_type
            or node.pos_type == node_type
        ), "Node type not set correctly"

    def identify_entry_exit(self):
        start_nodes = self.get_start_nodes()
        for nodename in start_nodes:
            self.set_node_type(nodename, NodePosType.ENTRY)
        end_nodes = self.get_end_nodes()
        for nodename in end_nodes:
            self.set_node_type(nodename, NodePosType.EXIT)

    def generate_probabilities(self):
        for node in self.nodes.values():
            assert np.logical_xor(
                node.type == NodeType.BRANCH, len(node.children) <= 1
            ), f"Node {node.name} with type {node.type} has {len(node.children)} children"
            if node.type == NodeType.BRANCH:
                node.assign_random_prob()

    def get_length(
        self, node: BBNode | str  # pyright: ignore[reportRedeclaration]
    ) -> int:
        if isinstance(node, str):
            node: BBNode | None = self._get_node(node)
        if node is None:
            raise ValueError(f"Node {node} not found in graph")
        return node.length

    def get_call_lines(
        self, node: BBNode | str  # pyright: ignore[reportRedeclaration]
    ) -> List[int]:
        if isinstance(node, str):
            node: BBNode | None = self._get_node(node)
        if node is None:
            raise ValueError(f"Node {node} not found in graph")
        return list(node.calls.keys())

    def set_call(
        self,
        node: BBNode | str,  # pyright: ignore[reportRedeclaration]
        line_num: int,
        func_name: str,
    ):
        if isinstance(node, str):
            node: BBNode | None = self._get_node(node)
        if node is None:
            raise ValueError(f"Node {node} not found in graph")
        if node.call_type != NodeCallType.CALL:
            raise ValueError(f"Node {node.name} is not a CALL node")
        if line_num not in node.calls:
            node.calls[line_num] = set()
        node.calls[line_num].add(func_name)

    def get_next_node(
        self,
        node: BBNode | str,  # pyright: ignore[reportRedeclaration]
        line_num: int,
        after_call: bool,
    ) -> Tuple[Optional[str], Optional[int], str]:
        if isinstance(node, str):
            node: BBNode | None = self._get_node(node)
        if node is None:
            raise ValueError(f"Node {node} not found in graph")
        # it is either next node or call node or None if no next node
        if (
            node.call_type == NodeCallType.CALL
            and line_num in node.calls
            and node.calls[line_num]
            and not after_call
        ):
            return (node.calls[line_num], 0, "call")
        elif line_num < node.length - 1:
            return (node.name, line_num + 1, "next line")
        elif len(node.children) == 0:
            return (None, None, "exit")
        else:
            return node.get_next_branch().name, 0, "next bb"  # type: ignore

    def draw(self, node2color: List[BBNode | str] = None) -> gv.Digraph:
        dot = gv.Digraph(format="png")
        for node in self.nodes.values():
            if node.pos_type in [NodePosType.ENTRY, NodePosType.EXIT]:
                shape = "doublecircle"
            elif node.type == NodeType.BRANCH:
                shape = "diamond"
            else:
                shape = "ellipse"
            dot.node(
                node.name, shape=shape, label=f"{node.name} ({node.length})"
            )
        for parent, children in self.edge_dict.items():
            for child in children:
                if parent.type == NodeType.BRANCH and hasattr(parent, "probs"):
                    label = f"{parent.probs[child]:.2f}"
                else:
                    label = ""
                dot.edge(parent.name, child.name, label=label)
        if node2color:
            for node in node2color:
                if isinstance(node, str):
                    node = self._get_node(node)
                if node and node.name in dot.node_attr:
                    dot.node(node.name, color="red", style="filled")
        for node in self.nodes.values():
            if node.call_type == NodeCallType.CALL:
                for line_num, func_name in node.calls.items():
                    dot.node(
                        f"{node.name}_call_{line_num}",
                        shape="plain",
                        label=f"Call {func_name}",
                    )
                    dot.edge(
                        node.name,
                        f"{node.name}_call_{line_num}",
                        style="dashed",
                        label=f"@L{line_num}",
                    )
        return dot


class FCNode(Node):
    def __init__(self, name: str, intra_cfg: Optional[IntraCFG] = None):
        super().__init__(name)
        self.entry: Optional[str] = None
        self.exit: Set[str] = set()
        self.intra_cfg: Optional[IntraCFG] = intra_cfg
        self.caller = self.parents
        self.callee = self.children
        self.calls: Dict[str, FCNode] = {}

    def __repr__(self):
        return f"FCNode({self.name}, Entry: {self.entry}, Exit: {self.exit}, Calls: {list(self.calls.keys())})"

    def setup_entry_exit(self):
        if self.intra_cfg:
            start_nodes = self.intra_cfg.get_start_nodes()
            end_nodes = self.intra_cfg.get_end_nodes()
            if len(start_nodes) != 1:
                raise ValueError(
                    f"Function {self.name} should have exactly one entry node, found {len(start_nodes)}"
                )
            self.entry = next(iter(start_nodes))
            self.exit = end_nodes

        else:
            raise ValueError(f"Intra CFG not set for function {self.name}")


class InterCFG(Graph[FCNode]):  # More like a inter-procedural CFG
    def __init__(self):
        super().__init__()
        self.funcs: Dict[str, FCNode] = self.nodes
        self.call_dict: Dict[FCNode, Set[FCNode]] = self.edge_dict
        # calls: caller -> callee -> [(calling node name, line number)]
        # It is optional as calling nodes are undefined during graph creation
        self.calls: Dict[str, Dict[str, List[Tuple[str, int]]]] = {}
        self.init_func: Optional[str] = None  # name of the initial function
        self.must_together_intra: Dict[
            Tuple[str, str], Set[Tuple[str, str]]
        ] = {}
        self.must_together_inter: Dict[
            Tuple[str, str], Set[Tuple[str, str]]
        ] = {}

    def make_node(
        self,
        name: str,
    ) -> FCNode:
        return FCNode(name)

    def add_node(
        self,
        node: FCNode | str,
    ) -> FCNode:
        if isinstance(node, str):
            node = self.make_node(node)
        if node.name in self.nodes:
            raise ValueError(f"Function with name {node.name} already exists")
        self.funcs[node.name] = node
        self.call_dict[node] = set()
        self.calls[node.name] = {}
        return node

    def add_func(
        self,
        func: FCNode | str,
    ) -> FCNode:
        return self.add_node(func)

    def get_funcs(self) -> List[str]:
        return self.get_nodes()

    def get_entry(
        self, func: FCNode | str  # pyright: ignore[reportRedeclaration]
    ) -> Optional[str]:
        if isinstance(func, str):
            func: FCNode | None = self._get_node(func)
        if func is None:
            raise ValueError(f"Function {func} not found in call graph")
        return func.entry

    def get_intra_cfg(
        self, func: FCNode | str  # pyright: ignore[reportRedeclaration]
    ) -> Optional[IntraCFG]:
        if isinstance(func, str):
            func: FCNode | None = self._get_node(func)
        if func is None:
            raise ValueError(f"Function {func} not found in call graph")
        return func.intra_cfg

    def compute_must_together_set(self, debug: bool = False):
        """
        Compute inter-procedural dominators and post-dominators.
        """
        if debug:
            logger.setLevel(logging.DEBUG)
        # initialize must_together of each node to intra-procedural dom and pdom
        for func in self.funcs.values():
            if func.intra_cfg is None:
                raise ValueError(f"Intra CFG not set for function {func.name}")
            if not func.intra_cfg.dom_dict:
                func.intra_cfg.compute_dominator()
            if not func.intra_cfg.pdom_dict:
                func.intra_cfg.compute_post_dominator()
            for node, doms in func.intra_cfg.dom_dict.items():
                self.must_together_intra[(func.name, node.name)] = {
                    (func.name, d.name) for d in doms
                }
            for node, pdoms in func.intra_cfg.pdom_dict.items():
                self.must_together_intra[(func.name, node.name)].update(
                    {(func.name, d.name) for d in pdoms}
                )
        self.must_together_inter = {}
        for key, value in self.must_together_intra.items():
            self.must_together_inter[key] = value.copy()

        def update_within_function(func: FCNode) -> bool:
            assert func.intra_cfg is not None
            is_update = False
            changed_inner = [True] * len(func.intra_cfg.nodes)
            while any(changed_inner):
                for i, node in enumerate(func.intra_cfg.nodes.values()):
                    new_must_together = self.must_together_inter.get(
                        (func.name, node.name), set()
                    ).copy()
                    for dom in func.intra_cfg.dom_dict.get(node, set()):
                        new_must_together.update(
                            self.must_together_inter.get(
                                (func.name, dom.name), set()
                            )
                        )
                    for pdom in func.intra_cfg.pdom_dict.get(node, set()):
                        new_must_together.update(
                            self.must_together_inter.get(
                                (func.name, pdom.name), set()
                            )
                        )
                    if new_must_together != self.must_together_inter.get(
                        (func.name, node.name), set()
                    ):
                        self.must_together_inter[(func.name, node.name)] = (
                            new_must_together
                        )
                        changed_inner[i] = True
                        is_update = True
                    else:
                        changed_inner[i] = False
            return is_update

        # inter-procedural analysis
        changed = True
        assert len(self.funcs) == len(
            self.call_dict.keys()
        ), "Function and call_dict length mismatch"
        while changed:
            changed = False
            for caller in self.funcs.values():
                for callee in self.call_dict.get(caller, set()):
                    for call_site_node, line_num in self.calls.get(
                        caller.name, {}
                    ).get(callee.name, []):
                        if call_site_node is None:
                            continue
                        call_site = (caller.name, call_site_node)
                        assert (
                            callee.entry is not None
                        ), f"Callee {callee.name} has no entry point"
                        callee_entry = (callee.name, callee.entry)
                        assert (
                            call_site in self.must_together_inter
                        ), f"Call site {call_site} not in must_together_inter"
                        assert (
                            callee_entry in self.must_together_inter
                        ), f"Callee entry {callee_entry} not in must_together_inter"
                        new_must_together = (
                            self.must_together_inter[call_site]
                            | self.must_together_inter[callee_entry]
                        )
                        if (
                            new_must_together
                            != self.must_together_inter[call_site]
                        ):
                            self.must_together_inter[call_site] = (
                                new_must_together
                            )
                            changed = True
                        if (
                            new_must_together
                            != self.must_together_inter[callee_entry]
                        ):
                            self.must_together_inter[callee_entry] = (
                                new_must_together
                            )
                            changed = True
                # update within the function
                func = caller
                changed |= update_within_function(func)
            logger.debug(
                f"Must-together set updated with {len(self.must_together_inter)} entries"
            )
        logger.info(
            f"Must-together set computed with {len(self.must_together_inter)} entries"
        )
        logger.setLevel(logging.INFO)

    def draw(
        self, func2color: Optional[List[FCNode | str]] = None
    ) -> gv.Digraph:
        dot = gv.Digraph(format="png")
        for func in self.funcs.values():
            dot.node(func.name, label=func.name)
        for caller, callees in self.call_dict.items():
            for callee in callees:
                none_cnt = 0
                for calling_node, line_num in self.calls.get(
                    caller.name, {}
                ).get(callee.name, []):
                    dot.edge(
                        caller.name,
                        callee.name,
                        label=(
                            f"{calling_node}@L{line_num}"
                            if calling_node
                            else f"None{none_cnt}"
                        ),
                    )
                    none_cnt += 1
        if func2color:
            for func in func2color:
                if isinstance(func, str):
                    func = self._get_node(func)
                if func and func.name in dot.node_attr:
                    dot.node(func.name, color="red", style="filled")
        return dot


class Execution:
    def __init__(self, inter_cfg: "Program", stack_traces=[]):
        self.inter_cfg = inter_cfg
        self.length = len(stack_traces)
        self.sts_dict: Dict[Tuple[Tuple[str, str, int], ...], List[int]] = (
            self.compute_st_dict(stack_traces)
        )
        self.st_frequency: Dict[Tuple[Tuple[str, str, int], ...], int] = (
            self.compute_st_frequency(self.sts_dict)
        )
        self.ln_frequency: Dict[Tuple[str, str, int], int] = (
            self.compute_ln_frequency(self.st_frequency)
        )
        self.bb_frequency: Dict[Tuple[str, str], int] = (
            self.compute_bb_frequency(self.st_frequency)
        )
        self.coverage: Set[Tuple[str, str]] = set(self.bb_frequency.keys())

    @staticmethod
    def compute_st_dict(
        stack_traces: List[Tuple[Tuple[str, str, int], ...]],
    ) -> Dict[Tuple[Tuple[str, str, int], ...], List[int]]:
        sts_dict: Dict[Tuple[Tuple[str, str, int], ...], List[int]] = {}
        for i, stack_trace in enumerate(stack_traces):
            if stack_trace in sts_dict:
                sts_dict[stack_trace].append(i)
            else:
                sts_dict[stack_trace] = [i]
        return sts_dict

    @staticmethod
    def compute_st_frequency(
        sts_dict: Dict[Tuple[Tuple[str, str, int], ...], List[int]],
    ) -> Dict[Tuple[Tuple[str, str, int], ...], int]:
        return {
            stack_trace: len(indices)
            for stack_trace, indices in sts_dict.items()
        }

    @staticmethod
    def compute_ln_frequency(
        st_frequency: Dict[Tuple[Tuple[str, str, int], ...], int],
    ) -> Dict[Tuple[str, str, int], int]:
        ln_freq: Dict[Tuple[str, str, int], int] = {}
        for stack_trace, freq in st_frequency.items():
            for func, bb, line_num in stack_trace:
                if (func, bb, line_num) in ln_freq:
                    ln_freq[(func, bb, line_num)] += freq
                else:
                    ln_freq[(func, bb, line_num)] = freq
        return ln_freq

    @staticmethod
    def compute_bb_frequency(
        st_frequency: Dict[Tuple[Tuple[str, str, int], ...], int],
    ) -> Dict[Tuple[str, str], int]:
        bb_freq: Dict[Tuple[str, str], int] = {}
        for stack_trace, freq in st_frequency.items():
            for func, bb, line_num in stack_trace:
                if (func, bb) in bb_freq:
                    bb_freq[(func, bb)] += freq
                else:
                    bb_freq[(func, bb)] = freq
        return bb_freq

    @staticmethod
    def get_bblvst_frequency(
        st_frequency: Dict[Tuple[Tuple[str, str, int], ...], int],
    ):
        bblvst_freq: Dict[Tuple[Tuple[str, str], ...], int] = {}
        for stack_trace, freq in st_frequency.items():
            bb_lv = tuple((line[0], line[1]) for line in stack_trace)
            if bb_lv in bblvst_freq:
                bblvst_freq[bb_lv] += freq
            else:
                bblvst_freq[bb_lv] = freq
        return bblvst_freq

    def get_ith_stack(
        self, i: int
    ) -> Optional[Tuple[Tuple[str, str, int], ...]]:
        if i < 0:
            raise ValueError("Index must be non-negative")
        if i >= self.length:
            return None
        for stack_trace, indices in self.sts_dict.items():
            if i in indices:
                return stack_trace
        raise ValueError(f"Index {i} not found in stack traces")

    def get_stack_traces(self) -> List[Tuple[Tuple[str, str, int], ...]]:
        """
        Reconstruct the list of stack traces from the frequency dictionary.
        """
        idx2st = {}
        for stack_trace, indices in self.sts_dict.items():
            for idx in indices:
                idx2st[idx] = stack_trace
        return [idx2st[i] for i in range(self.length)]

    def print_stack_traces(self):
        stack_traces = self.get_stack_traces()
        idx_indent = np.log10(len(stack_traces)) + 1
        for i, stack_trace in enumerate(stack_traces):
            print(
                f"[{i:>{int(idx_indent)}}] "
                + " -> ".join(
                    [
                        f"{func}:{bb}:L{line_num}"
                        for func, bb, line_num in stack_trace
                    ]
                )
            )


class Program:  # More like a program
    def __init__(self):
        self.inter_cfg: Optional[InterCFG] = None

    def get_total_bbs(self) -> Set[Tuple[str, str]]:
        if self.inter_cfg is None:
            raise ValueError("Call graph not set")
        total_bbs = set()
        for func in self.inter_cfg.get_funcs():
            intra_cfg = self.inter_cfg.get_intra_cfg(func)
            if intra_cfg is None:
                raise ValueError(f"Intra CFG not found for function {func}")
            for bb in intra_cfg.get_nodes():
                assert (
                    func,
                    bb,
                ) not in total_bbs, "Duplicate basic block found"
                total_bbs.add((func, bb))
        return total_bbs

    def execute(self) -> Execution:
        """
        Generate the sequence of stack traces by traversing the inter-procedural
        control flow graph.
        """
        ret = []
        assert self.inter_cfg is not None, "Call graph not set"
        assert (
            self.inter_cfg.init_func is not None
        ), "Initial function not set in the inter CFG"
        init_func: str = self.inter_cfg.init_func
        init_bb: str | None = self.inter_cfg.get_entry(init_func)
        assert (
            init_bb is not None
        ), f"Entry basic block not found for function {init_func}"
        stack = [(init_func, init_bb, 0)]
        ret.append(tuple(stack))
        after_call = False
        while stack:
            curr_func, curr_bb, curr_line = stack.pop()
            intra_cfg = self.inter_cfg.get_intra_cfg(curr_func)
            if intra_cfg is None:
                raise ValueError(
                    f"Intra CFG not found for function {curr_func}"
                )
            next_loc, next_line, next_type = intra_cfg.get_next_node(
                curr_bb, curr_line, after_call
            )
            after_call = False
            if next_loc is None:  # exit node
                after_call = True
            elif next_type == "call":
                stack.append(
                    (curr_func, curr_bb, curr_line)
                )  # stay in the current position
                next_func = next_loc
                next_bb = self.inter_cfg.get_entry(next_func)
                assert (
                    next_bb is not None
                ), f"Entry basic block not found for function {next_func}"
                stack.append(
                    (next_func, next_bb, 0)
                )  # go to the called function
            elif next_type in ["next line", "next bb"]:
                next_bb = next_loc
                assert (
                    next_line is not None
                ), "Next line number cannot be None as next_loc is not None"
                stack.append(
                    (curr_func, next_bb, next_line)
                )  # go to the next node in the current function
            ret.append(tuple(stack))
        ret.pop()  # remove the last empty stack
        return Execution(self, ret)

    def save(self, filename: str):
        with open(filename, "wb") as f:
            pickle.dump(self, f)
