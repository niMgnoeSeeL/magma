from graph import *
import numpy as np

# import random
import logging

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)
handler = logging.StreamHandler()
formatter = logging.Formatter(
    "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
handler.setFormatter(formatter)
logger.addHandler(handler)


def generate_intra_cfg(
    num_nodes: int,
    avg_length: int = 5,
    name_prefix: str = "N",
    debug: bool = False,
) -> IntraCFG:
    assert num_nodes > 0, "Number of nodes must be greater than 0"
    assert num_nodes != 2, "Number of nodes cannot be 2 in a well-formed graph"
    if debug:
        logger.setLevel(logging.DEBUG)
    cfg = IntraCFG()
    P = name_prefix

    def length_sample():
        k = avg_length  # shape parameter
        theta = 1  # scale parameter
        length = np.random.gamma(shape=k, scale=theta)
        return np.ceil(length).astype(int)

    init_node = cfg.add_node(f"{P}0", length=length_sample())
    logger.debug(f"Initial node created: {init_node}")
    while len(cfg.nodes) < num_nodes:
        logger.debug(f"Current number of nodes: {len(cfg.nodes)}")
        num_remain = num_nodes - len(cfg.nodes)
        if num_remain >= 5 or num_remain == 3:  # create a branch
            node2split = np.random.choice(list(cfg.nodes.values()))
            logger.debug(f"Node selected for splitting: {node2split}")
            cfg.set_node_type(node2split, NodeType.BRANCH)
            prev_children = list(node2split.children)
            for child in prev_children:
                cfg.remove_edge(node2split, child)
                logger.debug(f"Removed edge from {node2split} to {child}")
            left_child = cfg.add_node(
                f"{P}{len(cfg.nodes)}", length=length_sample()
            )
            logger.debug(f"Left child created: {left_child}")
            right_child = cfg.add_node(
                f"{P}{len(cfg.nodes)}", length=length_sample()
            )
            logger.debug(f"Right child created: {right_child}")
            closing_node = cfg.add_node(
                f"{P}{len(cfg.nodes)}", length=length_sample()
            )
            logger.debug(f"Closing node created: {closing_node}")
            cfg.add_edge(node2split, left_child)
            logger.debug(f"Edge added from {node2split} to {left_child}")
            cfg.add_edge(node2split, right_child)
            logger.debug(f"Edge added from {node2split} to {right_child}")
            cfg.add_edge(left_child, closing_node)
            logger.debug(f"Edge added from {left_child} to {closing_node}")
            cfg.add_edge(right_child, closing_node)
            logger.debug(f"Edge added from {right_child} to {closing_node}")
            for child in prev_children:
                cfg.add_edge(closing_node, child)
                logger.debug(f"Edge added from {closing_node} to {child}")
            if len(prev_children) > 1:
                cfg.set_node_type(closing_node, NodeType.BRANCH)
                logger.debug(f"Closing node set to BRANCH type: {closing_node}")
        elif num_remain in [2, 4]:  # create a branch w/o closing node
            node2split = np.random.choice(
                [
                    node
                    for node in cfg.nodes.values()
                    if node.type == NodeType.NON_BRANCH
                ]
            )
            logger.debug(f"Node selected for splitting: {node2split}")
            cfg.set_node_type(node2split, NodeType.BRANCH)
            prev_children = list(node2split.children)
            for child in prev_children:
                cfg.remove_edge(node2split, child)
                logger.debug(f"Removed edge from {node2split} to {child}")
            left_child = cfg.add_node(
                f"{P}{len(cfg.nodes)}", length=length_sample()
            )
            logger.debug(f"Left child created: {left_child}")
            right_child = cfg.add_node(
                f"{P}{len(cfg.nodes)}", length=length_sample()
            )
            logger.debug(f"Right child created: {right_child}")
            cfg.add_edge(node2split, left_child)
            logger.debug(f"Edge added from {node2split} to {left_child}")
            cfg.add_edge(node2split, right_child)
            logger.debug(f"Edge added from {node2split} to {right_child}")
            for child in prev_children:
                cfg.add_edge(left_child, child)
                logger.debug(f"Edge added from {left_child} to {child}")
                cfg.add_edge(right_child, child)
                logger.debug(f"Edge added from {right_child} to {child}")
            if len(prev_children) > 1:
                cfg.set_node_type(left_child, NodeType.BRANCH)
                cfg.set_node_type(right_child, NodeType.BRANCH)
                logger.debug(
                    f"Left and right children set to BRANCH type: {left_child}, {right_child}"
                )
        elif num_remain == 1:
            raise ValueError(
                "Cannot create a well-formed cfg with only one node remaining"
            )
        else:
            raise ValueError(
                f"Unexpected number of remaining nodes: {num_remain}"
            )
    # Identify the entry and exit nodes
    cfg.identify_entry_exit()
    cfg.generate_probabilities()
    logger.setLevel(logging.INFO)
    return cfg


def generate_inter_cfg(num_funcs: int, debug: bool = False) -> InterCFG:
    if debug:
        logger.setLevel(logging.DEBUG)
    assert num_funcs > 0, "Number of functions must be greater than 0"
    inter_cfg = InterCFG()
    inter_cfg.add_node("F0")
    inter_cfg.init_func = "F0"
    logger.debug("Main function node created")
    for i in range(1, num_funcs):
        func_name = f"F{i}"
        func_node = inter_cfg.add_node(func_name)
        logger.debug(f"Function node created: {func_node}")
        # Randomly decide how many functions call this function
        choice_range = range(1, 2 * i)
        p = (1 / np.arange(1, len(choice_range) + 1)) ** 2
        p /= p.sum()  # Normalize probabilities
        num_calls = np.random.choice(choice_range, p=p)
        logger.debug(
            f"{func_name} will be called {num_calls} times (duplicates allowed)"
        )
        callers = np.random.choice(np.arange(i), num_calls, replace=True)
        for caller_index in callers:
            caller_name = f"F{caller_index}"
            caller_node = inter_cfg.nodes[caller_name]
            inter_cfg.add_edge(caller_node, func_node)
            logger.debug(
                f"Edge added from {caller_name} to {func_name} in call graph"
            )
            inter_cfg.calls.setdefault(caller_name, {}).setdefault(
                func_name, []
            ).append(
                (
                    None,
                    None,
                )  # (None, None) for calling node name and line number
            )
            logger.debug(f"Call recorded: {caller_name} calls {func_name}")
    logger.setLevel(logging.INFO)
    return inter_cfg


def generate_program(
    num_nodes: int,
    num_func: int = -1,
    num_node_per_func: int | List[int] = -1,
    split_method: str = "random",
    debug: bool = False,
) -> Program:
    if debug:
        logger.setLevel(logging.DEBUG)

    program = Program()

    # 1. Get the number of functions and nodes per function
    if isinstance(num_node_per_func, list):
        assert (
            len(num_node_per_func) == num_func
        ), "If num_node_per_func is a list, its length must match num_func"
        assert (
            sum(num_node_per_func) == num_nodes
        ), "Sum of num_node_per_func must equal num_nodes"
    else:
        if num_node_per_func == -1:
            num_node_per_func = 20
        if num_func == -1:
            num_func = num_nodes // num_node_per_func
            num_func = np.random.choice(
                [num_func, num_func + 1, num_func - 1]
            )  # a little randomness
        assert num_func > 0, f"num_func must be greater than 0, got {num_func}"

        def split_random(total, parts):
            cuts = sorted(
                np.random.choice(range(1, total), parts - 1, replace=False)
            )
            return np.diff([0] + cuts + [total])

        def split_equal(total, parts):
            base = total // parts
            remainder = total % parts
            return [
                int(base + 1) if i < remainder else int(base)
                for i in range(parts)
            ]

        def split_similar(total, parts, max_ratio=2.5, max_attempts=1000):
            assert parts > 0 and total >= parts, "Total must be >= parts > 0"

            min_val = 1  # start from the smallest possible minimum value

            # incrementally increase min_val if no valid split is found
            while max_attempts > 0:
                max_attempts -= 1
                values = [
                    min_val
                ] * parts  # initialize all parts with the minimum value
                remaining = (
                    total - min_val * parts
                )  # remaining amount to distribute
                # randomly distribute the remaining values without exceeding max_val
                remaining_split = split_random(remaining, parts)
                values = np.array(values) + np.array(remaining_split)
                if max(values) / min(values) <= max_ratio:
                    return values.tolist()
                min_val += 1  # increase the minimum value and try again
            raise ValueError(
                f"Could not find a valid split after {max_attempts} attempts"
            )

        while True:
            if split_method == "equal":
                num_node_per_func = split_equal(num_nodes, num_func)
            elif split_method == "random":
                num_node_per_func = split_random(num_nodes, num_func)
            elif split_method == "similar":
                num_node_per_func = split_similar(num_nodes, num_func)
            else:
                raise ValueError(f"Unknown split_method: {split_method}")
            if all(n != 2 for n in num_node_per_func):
                break
    logger.debug(
        f"Number of functions: {num_func}, Nodes per function: {num_node_per_func}"
    )

    # 2. Generate the intra CFGs for each function
    intra_cfgs = []
    for i in range(num_func):
        num_nodes_in_func = num_node_per_func[i]
        intra_cfg = generate_intra_cfg(num_nodes_in_func, name_prefix=f"F{i}_N")
        intra_cfgs.append(intra_cfg)
        logger.debug(
            f"Intra CFG for function {i} created with {num_nodes_in_func} nodes"
        )

    # 3. Create the call graph
    inter_cfg = generate_inter_cfg(num_func, debug=debug)
    program.inter_cfg = inter_cfg
    logger.debug(
        "Call graph (Inter CFG) created and assigned to program object"
    )

    # 4. Assign intra CFGs to functions in the call graph
    for func_name, func_node in inter_cfg.funcs.items():
        func_index = int(func_name[1:])
        func_node.intra_cfg = intra_cfgs[func_index]
        func_node.setup_entry_exit()  # set entry and exit nodes

    # 5. Select the node in the caller's intra CFG that calls the callee function
    for caller_name, callee_dict in inter_cfg.calls.items():
        caller_intra_cfg = inter_cfg.funcs[caller_name].intra_cfg
        if caller_intra_cfg is None:
            raise ValueError(f"Intra CFG for function {caller_name} is not set")
        for callee_name in callee_dict.keys():
            for i in range(len(callee_dict[callee_name])):
                # select a (random node, line number) in caller's intra CFG to
                # be the calling node and line number for callee function
                while True:
                    calling_node = np.random.choice(
                        caller_intra_cfg.get_nodes()
                    )
                    non_calling_lines = [
                        line
                        for line in range(
                            caller_intra_cfg.get_length(calling_node)
                        )
                        if line
                        not in caller_intra_cfg.get_call_lines(calling_node)
                    ]
                    if len(non_calling_lines) == 0:
                        continue
                    calling_line = np.random.choice(non_calling_lines)
                    break
                callee_dict[callee_name][i] = (calling_node, calling_line)
                logger.debug(
                    f"Calling node for {caller_name} -> {callee_name} set to {calling_node}@L{calling_line}"
                )
                # set the calling node's type to CALL
                caller_intra_cfg.set_node_type(calling_node, NodeCallType.CALL)
                caller_intra_cfg.set_call(
                    calling_node, calling_line, callee_name
                )

    logger.setLevel(logging.INFO)
    return program
