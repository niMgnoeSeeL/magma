from typing import Dict, List, Set, Tuple, FrozenSet
import numpy as np
from graph import Execution
import logging


logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)
handler = logging.StreamHandler()
formatter = logging.Formatter(
    "%(asctime)s - %(name)s - %(funcName)s - %(lineno)d - %(levelname)s - %(message)s"
)
handler.setFormatter(formatter)
logger.addHandler(handler)


class Estimator:
    @staticmethod
    def set_log_level(level: int) -> None:
        logger.setLevel(level)

    @staticmethod
    def good_turing_exec(executions: List[Execution]) -> float:
        """
        Good-Turing estimator based on executions.
        """
        bb_frequency: Dict[Tuple[str, str], int] = {}
        for execution in executions:
            for bb in execution.coverage:
                if bb in bb_frequency:
                    bb_frequency[bb] += 1
                else:
                    bb_frequency[bb] = 1
        singleton_bbs = {bb for bb, freq in bb_frequency.items() if freq == 1}
        n1 = len(singleton_bbs)
        n = len(executions)
        if n == 0:
            return 0.0
        logger.debug(f"n1: {n1}, n: {n}")
        logger.debug("Singleton BBs:")
        for bb in sorted(singleton_bbs):
            logger.debug(f"  {bb}")
        return n1 / n

    @staticmethod
    def dep_turing_exec(executions: List[Execution]) -> float:
        """
        Dependent-Turing estimator based on executions.
        """
        bb_frequency: Dict[Tuple[str, str], int] = {}
        for execution in executions:
            for bb in execution.coverage:
                if bb in bb_frequency:
                    bb_frequency[bb] += 1
                else:
                    bb_frequency[bb] = 1
        singleton_bbs = {bb for bb, freq in bb_frequency.items() if freq == 1}
        exec_with_singleton_bbs = []
        for bb in sorted(singleton_bbs):
            execution_idxs_where_bb_appears = []
            for idx, execution in enumerate(executions):
                if bb in execution.coverage:
                    execution_idxs_where_bb_appears.append(idx)
            assert (
                len(execution_idxs_where_bb_appears) == 1
            ), f"BB {bb} appears in executions {execution_idxs_where_bb_appears} more than once!"
            exec_with_singleton_bbs.append(execution_idxs_where_bb_appears[0])
        logger.debug(f"Singleton BBs ({len(singleton_bbs)}):")
        for bb, exec_idx in sorted(
            zip(singleton_bbs, exec_with_singleton_bbs),
            key=lambda x: (x[1], x[0]),
        ):
            logger.debug(f"  {bb} (in E{exec_idx})")
        n1 = len(set(exec_with_singleton_bbs))
        n = len(executions)
        logger.debug(
            f"Number of executions with singleton BBs: {n1}, total executions: {n}"
        )
        if n == 0:
            return 0.0
        return n1 / n

    @staticmethod
    def st_dict_to_frequency(
        st_dict: Dict[Tuple[Tuple[str, str, int], ...], List[Tuple[int, int]]],
    ) -> Dict[Tuple[Tuple[str, str, int], ...], int]:
        """
        Convert stack trace dictionary to frequency dictionary.
        """
        return {st: len(occurrences) for st, occurrences in st_dict.items()}

    @staticmethod
    def good_turing_line(
        st_dict: Dict[Tuple[Tuple[str, str, int], ...], List[Tuple[int, int]]],
    ) -> float:
        """
        Good-Turing estimator based on line frequencies.
        """
        st_frequency = Estimator.st_dict_to_frequency(st_dict)
        line_freq: Dict[Tuple[str, str, int], int] = (
            Execution.compute_ln_frequency(st_frequency)
        )
        singleton_lines = {
            line for line, freq in line_freq.items() if freq == 1
        }
        n1 = len(singleton_lines)
        n = sum(st_frequency.values())
        logger.debug(f"n1: {n1}, n: {n}")
        logger.debug("Singleton lines:")
        for line in sorted(singleton_lines):
            logger.debug(f"  {line}")
        if n == 0:
            return 0.0
        return n1 / n

    @staticmethod
    def dep_turing_line(
        st_dict: Dict[Tuple[Tuple[str, str, int], ...], List[Tuple[int, int]]],
    ) -> float:
        """
        Dependent-Turing estimator based on line frequencies.
        """
        st_frequency = Estimator.st_dict_to_frequency(st_dict)
        line_freq: Dict[Tuple[str, str, int], int] = (
            Execution.compute_ln_frequency(st_frequency)
        )
        singleton_lines = {
            line for line, freq in line_freq.items() if freq == 1
        }
        exec_with_singleton_lines = []
        for line in sorted(singleton_lines):
            execution_idxs_where_line_appears = []
            for st in st_frequency.keys():
                if line in st:
                    exec_offsets = st_dict[st]
                    execution_idxs_where_line_appears += exec_offsets
            assert (
                len(execution_idxs_where_line_appears) == 1
            ), f"Line {line} appears in executions {execution_idxs_where_line_appears} more than once!"
            exec_with_singleton_lines.append(
                execution_idxs_where_line_appears[0]
            )
        logger.debug(f"Singleton lines ({len(singleton_lines)}):")
        for line, (exec_idx, offset) in sorted(
            zip(singleton_lines, exec_with_singleton_lines),
            key=lambda x: (x[1][0], x[1][1], x[0]),
        ):
            logger.debug(f"  {line} (in E{exec_idx}-O{offset})")
        st_with_singleton_lines = [
            st
            for st in st_frequency
            if any(line in singleton_lines for line in st)
        ]
        # all frequency of stack traces containing singleton lines should be 1
        assert all(st_frequency[st] == 1 for st in st_with_singleton_lines)
        n1 = len(st_with_singleton_lines)
        n = sum(st_frequency.values())
        logger.debug(
            f"Number of stack traces with singleton lines: {n1}, total stack traces: {n}"
        )
        if n == 0:
            return 0.0
        return n1 / n

    @staticmethod
    def good_turing_bb(
        st_dict: Dict[Tuple[Tuple[str, str, int], ...], List[Tuple[int, int]]],
    ) -> float:
        """
        Good-Turing estimator based on basic block coverage.
        """
        st_frequency = Estimator.st_dict_to_frequency(st_dict)
        bb_frequency: Dict[Tuple[str, str], int] = (
            Execution.compute_bb_frequency(st_frequency)
        )
        singleton_bbs = {bb for bb, freq in bb_frequency.items() if freq == 1}
        n1 = len(singleton_bbs)
        n = sum(st_frequency.values())
        logger.debug(f"n1: {n1}, n: {n}")
        logger.debug("Singleton BBs:")
        for bb in sorted(singleton_bbs):
            logger.debug(f"  {bb}")
        if n == 0:
            return 0.0
        return n1 / n

    @staticmethod
    def dep_turing_bb(
        st_dict: Dict[Tuple[Tuple[str, str, int], ...], List[Tuple[int, int]]],
    ) -> float:
        """
        Dependent-Turing estimator based on basic block coverage.
        """
        st_frequency = Estimator.st_dict_to_frequency(st_dict)
        bb_frequency: Dict[Tuple[str, str], int] = (
            Execution.compute_bb_frequency(st_frequency)
        )
        singleton_bbs = {bb for bb, freq in bb_frequency.items() if freq == 1}
        exec_with_singleton_bbs = []
        for bb in sorted(singleton_bbs):
            execution_idxs_where_bb_appears = []
            for st in st_frequency.keys():
                if bb in [(line[0], line[1]) for line in st]:
                    exec_offsets = st_dict[st]
                    execution_idxs_where_bb_appears += exec_offsets
            assert (
                len(execution_idxs_where_bb_appears) == 1
            ), f"BB {bb} appears in stack traces {execution_idxs_where_bb_appears} more than once!"
            exec_with_singleton_bbs.append(execution_idxs_where_bb_appears[0])
        logger.debug(f"Singleton BBs ({len(singleton_bbs)}):")
        for bb, (exec_idx, offset) in sorted(
            zip(singleton_bbs, exec_with_singleton_bbs),
            key=lambda x: (x[1][0], x[1][1], x[0]),
        ):
            logger.debug(f"  {bb} (in E{exec_idx}-O{offset})")
        st_with_singleton_bbs = [
            st
            for st in st_frequency
            if any((line[0], line[1]) in singleton_bbs for line in st)
        ]
        # all frequency of stack traces containing singleton bbs should be 1
        assert all(st_frequency[st] == 1 for st in st_with_singleton_bbs)
        n1 = len(st_with_singleton_bbs)
        n = sum(st_frequency.values())
        logger.debug(
            f"Number of stack traces with singleton BBs: {n1}, total stack traces: {n}"
        )
        if n == 0:
            return 0.0
        return n1 / n

    @staticmethod
    def dep_turing_bb_extend(
        st_dict: Dict[Tuple[Tuple[str, str, int], ...], List[Tuple[int, int]]],
        must_together: Dict[Tuple[str, str], Set[Tuple[str, str]]],
    ) -> float:
        """
        Dependent-Turing estimator based on basic block coverage.
        This version extends the bb level stack trace to include all bbs that
        must have been executed together with the original bbs in the stack trace.
        """
        st_frequency = Estimator.st_dict_to_frequency(st_dict)
        bblv_st_frequency: Dict[Tuple[Tuple[str, str], ...], int] = (
            Execution.get_bblvst_frequency(st_frequency)
        )
        bblv_st_to_st_map: Dict[
            Tuple[Tuple[str, str], ...], List[Tuple[Tuple[str, str, int], ...]]
        ] = {}
        for st in st_frequency.keys():
            bblv_st = tuple((line[0], line[1]) for line in st)
            if bblv_st in bblv_st_to_st_map:
                bblv_st_to_st_map[bblv_st].append(st)
            else:
                bblv_st_to_st_map[bblv_st] = [st]
        extended_covered_bb_list: List[Set[Tuple[str, str]]] = []
        bblv_st_frequency_keys = list(bblv_st_frequency.keys())
        for bblv_st in bblv_st_frequency_keys:
            covered_bb: Set[Tuple[str, str]] = set()
            for bb in bblv_st:
                covered_bb.update(must_together.get(bb, {bb}))
            extended_covered_bb_list.append(covered_bb)
        bb_frequency: Dict[Tuple[str, str], int] = {}
        for covered_bb, bblv_st in zip(
            extended_covered_bb_list, bblv_st_frequency_keys
        ):
            freq = bblv_st_frequency[bblv_st]
            for bb in covered_bb:
                if bb in bb_frequency:
                    bb_frequency[bb] += freq
                else:
                    bb_frequency[bb] = freq
        singleton_bbs = {bb for bb, freq in bb_frequency.items() if freq == 1}
        exec_with_singleton_bbs = []
        for bb in sorted(singleton_bbs):
            execution_idxs_where_bb_appears = []
            for bblv_st, covered_bb in zip(
                bblv_st_frequency_keys, extended_covered_bb_list
            ):
                if bb in covered_bb:
                    for st in bblv_st_to_st_map[bblv_st]:
                        execution_idxs_where_bb_appears += st_dict[st]
            assert (
                len(execution_idxs_where_bb_appears) == 1
            ), f"BB {bb} appears in stack traces {execution_idxs_where_bb_appears} more than once!"
            exec_with_singleton_bbs.append(execution_idxs_where_bb_appears[0])
        logger.debug(f"Singleton BBs ({len(singleton_bbs)}):")
        for bb, (exec_idx, offset) in sorted(
            zip(singleton_bbs, exec_with_singleton_bbs),
            key=lambda x: (x[1][0], x[1][1], x[0]),
        ):
            logger.debug(f"  {bb} (in E{exec_idx}-O{offset})")
        st_with_singleton_bbs = [
            bblv_st
            for bblv_st, freq in zip(
                bblv_st_frequency.keys(), bblv_st_frequency.values()
            )
            if any(bb in singleton_bbs for bb in bblv_st)
        ]
        # all frequency of stack traces containing singleton bbs should be 1
        assert all(
            bblv_st_frequency[bblv_st] == 1 for bblv_st in st_with_singleton_bbs
        )
        n1 = len(st_with_singleton_bbs)
        n = sum(bblv_st_frequency.values())
        logger.debug(
            f"Number of extended covered basic blocks with singleton BBs: {n1}, total extended covered basic blocks: {n}"
        )
        if n == 0:
            return 0.0
        return n1 / n
