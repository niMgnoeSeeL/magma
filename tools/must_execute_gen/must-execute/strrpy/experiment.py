from graph import Program, Execution
from estimator import Estimator
from typing import Dict, Tuple, List, Set, cast
import numpy as np
import pandas as pd

import logging

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)
handler = logging.StreamHandler()
formatter = logging.Formatter(
    "%(asctime)s - %(name)s - %(funcName)s - %(lineno)d - %(levelname)s - %(message)s"
)
handler.setFormatter(formatter)
logger.addHandler(handler)


class Lab:
    """
    A class representing a experiment lab.
    What to do:
      - define program
      - execute program to get stack traces, execution, coverage
      - get the visible data, i.e., stack traces
      - compute the missing mass
      - use estimator to estimate the missing mass
    """

    def __init__(self, program: Program, num_total_runs: int):
        self.program = program
        self.num_total_runs = num_total_runs
        logger.info(f"Executing {num_total_runs} runs...")
        self.executions = self.execute(num_total_runs)
        logger.info(f"Execution finished; collected {self.num_total_runs} runs")
        self.total_timeunits = self.get_total_timeunits()
        logger.info(f"Total timeunits: {self.total_timeunits}")
        self.total_covered_bb = self.get_covered_bb(self.executions)
        logger.info(
            f"Current coverage: {len(self.total_covered_bb)} / {len(self.program.get_total_bbs())}"
        )

    def execute(self, num_runs: int) -> List[Execution]:
        if num_runs > 0:
            return [self.program.execute() for _ in range(num_runs)]
        elif num_runs == -1:
            # This indicates running until the minimum frequency of all basic blocks is at least 10.
            executions = []
            bb_frequency: Dict[Tuple[str, str], int] = {}
            while True:
                execution = self.program.execute()
                executions.append(execution)
                for bb in execution.coverage:
                    bb_frequency[bb] = bb_frequency.get(bb, 0) + 1
                if (
                    len(bb_frequency) == len(self.program.get_total_bbs())
                    and min(bb_frequency.values()) >= 10
                ):
                    break
            self.num_total_runs = len(executions)
            return executions
        else:
            raise ValueError("num_runs must be positive or -1")

    def get_total_timeunits(self) -> int:
        return sum(execution.length for execution in self.executions)

    @staticmethod
    def get_covered_bb(executions) -> Set[Tuple[str, str]]:
        covered_bb: Set[Tuple[str, str]] = set()
        for execution in executions:
            covered_bb |= execution.coverage
        return covered_bb

    def get_uncovered_bb(self) -> Set[Tuple[str, str]]:
        total_bbs = self.program.get_total_bbs()
        return total_bbs - self.total_covered_bb

    def get_true_dp(
        self, train_data: Dict[Tuple[Tuple[str, str, int], ...], int]
    ) -> float:
        bb_freq = Execution.compute_bb_frequency(train_data)
        covered_bb = set(bb_freq.keys())
        num_new_exec = 0
        for execution in self.executions:
            if execution.coverage - covered_bb:
                num_new_exec += 1
        return num_new_exec / self.num_total_runs

    def get_train_data(
        self, expr_config: Dict[str, int | float | str]
    ) -> List[Execution]:
        """
        Subsample the executions to form the training set.
        Returns:
            train_executions: The list of training executions.
            train_timeunits: The total timeunits in the training set.
            train_covered_bb: The set of covered basic blocks in the training set.
            true_dp: The true discovery probability on the training set.
        """
        assert (
            "train_ratio" in expr_config or "train_num" in expr_config
        ), "Either train_ratio or train_num must be specified"
        if "train_ratio" in expr_config:
            expr_config["train_ratio"] = cast(float, expr_config["train_ratio"])
            assert (
                0.0 < expr_config["train_ratio"] <= 1.0
            ), "train_ratio must be in (0.0, 1.0]"
            num_train_runs = int(
                self.num_total_runs * expr_config["train_ratio"]
            )
        else:
            expr_config["train_num"] = cast(int, expr_config["train_num"])
            assert (
                0 < expr_config["train_num"] <= self.num_total_runs
            ), "train_num must be in (0, num_total_runs]"
            num_train_runs = int(expr_config["train_num"])
        logger.info(f"Number of training runs: {num_train_runs}")
        if expr_config.setdefault("train_from", "start") == "start":
            train_executions = self.executions[:num_train_runs]
        elif expr_config["train_from"] == "random":
            train_execution_idxs = np.random.choice(
                len(self.executions),
                num_train_runs,
                replace=False,
            )
            train_executions = [
                self.executions[idx] for idx in train_execution_idxs
            ]
        else:
            raise ValueError("train_from must be either 'start' or 'random'")
        return train_executions

    def get_profile_data(
        self,
        expr_config: Dict[str, int | float | str],
        train_executions: List[Execution],
        train_timeunits: int,
    ) -> Tuple[
        Dict[Tuple[Tuple[str, str, int], ...], List[Tuple[int, int]]],
        int,
        Set[Tuple[str, str]],
        List[Execution],
    ]:
        """
        Sample stack traces from the training executions based on the profiling configuration.
        Returns:
            profile_sts: The frequency of stack traces in the profiling set.
            profile_timeunits: The total timeunits in the profiling set.
            profile_covered_bb: The set of covered basic blocks in the profiling set.
            profile_executions: The list of executions used for profiling.
        """
        # Determine the sampling timeunits.
        if "profile_interval" in expr_config:
            sample_timeunits = np.arange(
                0, train_timeunits, expr_config["profile_interval"]
            )
        elif (
            "profile_num_sample" in expr_config
            or "profile_ratio" in expr_config
        ):
            if "profile_num_sample" in expr_config:
                if isinstance(expr_config["profile_num_sample"], int):
                    num_samples = int(expr_config["profile_num_sample"])
                elif expr_config["profile_num_sample"] == "train":
                    num_samples = len(train_executions)
                else:
                    raise ValueError(
                        "profile_num_sample must be either an integer or 'train'"
                    )
            else:
                num_samples = int(
                    train_timeunits * float(expr_config["profile_ratio"])
                )
            sample_timeunits = [
                round(train_timeunits * i / num_samples)
                for i in range(num_samples)
            ]
            if len(sample_timeunits) != len(set(sample_timeunits)):
                raise ValueError(
                    "profile_num_sample is too large, causing duplicate samples"
                )
        else:
            raise ValueError(
                "Either profile_interval or profile_num_sample/profile_ratio must be specified"
            )
        intervals = np.diff(sample_timeunits)

        # Determine the starting offset.
        if isinstance(expr_config.setdefault("profile_offset", 0), int):
            offset = int(expr_config["profile_offset"])
        elif expr_config["profile_offset"] == "random":
            offset = (
                np.random.randint(0, intervals[0]) if len(intervals) > 0 else 0
            )
        else:
            raise ValueError(
                "profile_offset must be either an integer or 'random'"
            )
        logger.info(
            f"Number of profiling samples: {len(intervals) + 1} starting from offset {offset}"
        )

        # Sample stack traces from the training executions.
        profile_sts: Dict[
            Tuple[Tuple[str, str, int], ...], List[Tuple[int, int]]
        ] = {}
        profile_executions = []
        curr_execution_idx = 0
        interval_idx = 0
        while True:
            execution = train_executions[curr_execution_idx]
            st = execution.get_ith_stack(offset)
            assert (
                st is not None
            ), f"Stack trace is None for execution {curr_execution_idx} at offset {offset}"
            if (
                train_st_depth := int(expr_config.get("train_st_depth", 0))
            ) > 0:
                st = st[-train_st_depth:]  # keep only the last n stack frames
            if st:
                # profile_sts[st] = profile_sts.get(st, 0) + 1
                if st not in profile_sts:
                    profile_sts[st] = []
                profile_sts[st].append((curr_execution_idx, offset))
                if execution not in profile_executions:
                    profile_executions.append(execution)
                if interval_idx >= len(intervals):
                    break
                offset += intervals[interval_idx]
                interval_idx += 1
            else:
                offset -= execution.length
                curr_execution_idx += 1
        profile_timeunits = sum(len(v) for v in profile_sts.values())
        assert (
            profile_timeunits == len(intervals) + 1
        ), f"{profile_timeunits} vs {len(intervals)+1}"
        profile_covered_bb = set()
        for st in profile_sts.keys():
            for func, bb, _ in st:
                profile_covered_bb.add((func, bb))
        logger.info(
            f"Profiling coverage: {len(profile_covered_bb)} / {len(self.program.get_total_bbs())}"
        )
        return (
            profile_sts,
            profile_timeunits,
            profile_covered_bb,
            profile_executions,
        )

    def get_default_output(self) -> Dict[str, float]:
        return {
            "total_runs": self.num_total_runs,
            "total_timeunits": self.total_timeunits,
            "totoal_covered_bb": len(self.total_covered_bb),
        }

    def train_stats(
        self, train_executions: List[Execution]
    ) -> Tuple[int, Set[Tuple[str, str]], float]:
        """
        Return train_timeunits, train_covered_bb, true_dp
        """
        train_timeunits = sum(
            execution.length for execution in train_executions
        )
        logger.debug(f"Training timeunits: {train_timeunits}")
        train_covered_bb = self.get_covered_bb(train_executions)
        logger.debug(
            f"Training coverage: {len(train_covered_bb)} / {len(self.program.get_total_bbs())}"
        )
        true_dp = self.get_true_dp(
            {
                st: len(idxs)
                for execution in train_executions
                for st, idxs in execution.sts_dict.items()
            }
        )
        logger.debug(f"True Discovery Probability (True_DP): {true_dp}")
        return train_timeunits, train_covered_bb, true_dp

    def experiment_one(
        self,
        expr_config: Dict[str, int | float | str],
        estimators: List[str],
        debug: bool = False,
    ) -> Dict[str, float]:
        if debug:
            logger.setLevel(logging.DEBUG)
            Estimator.set_log_level(logging.DEBUG)
        output: Dict[str, float] = self.get_default_output()
        train_executions = self.get_train_data(expr_config)
        train_timeunits, train_covered_bb, true_dp = self.train_stats(
            train_executions
        )
        output["train_runs"] = len(train_executions)
        output["train_timeunits"] = train_timeunits
        output["train_covered_bb"] = len(train_covered_bb)
        output["true_dp"] = true_dp

        # output["est_dp_Good-Turing-Exec"] = Estimator.good_turing_exec(
        #     train_executions
        # )
        logger.debug(
            f"Estimating using Dependent-Turing on all training executions ({len(train_executions)} runs)..."
        )
        output["est_dp_Dep-Turing-Exec"] = Estimator.dep_turing_exec(
            train_executions
        )
        logger.debug(
            f"Estimated DP: {output['est_dp_Dep-Turing-Exec']}, True DP: {true_dp}"
        )

        (
            profile_sts,
            profile_timeunits,
            profile_covered_bb,
            profile_executions,
        ) = self.get_profile_data(
            expr_config, train_executions, train_timeunits
        )
        output["profile_runs"] = len(profile_executions)
        output["profile_timeunits"] = profile_timeunits
        output["profile_covered_bb"] = len(profile_covered_bb)

        # output["est_dp_Good-Turing-ProfExec"] = Estimator.good_turing_exec(
        #     profile_executions
        # )
        logger.debug(
            f"Estimating using Dependent-Turing on executions appeared in profiling ({len(profile_executions)} runs)..."
        )
        output["est_dp_Dep-Turing-ProfExec"] = Estimator.dep_turing_exec(
            profile_executions
        )
        logger.debug(
            f"Estimated DP: {output['est_dp_Dep-Turing-ProfExec']}, True DP: {true_dp}"
        )

        logger.debug(
            f"Estimating using line-based and bb-based estimators on {profile_timeunits} sampled stack traces..."
        )
        assert (
            self.program.inter_cfg is not None
        ), "inter_cfg must be set in the program for Dependent-Turing estimators"
        for estimator in estimators:
            if estimator == "Good-Turing-Ln":
                est_dp = Estimator.good_turing_line(profile_sts)
                output["est_dp_Good-Turing-Ln"] = est_dp
            if estimator == "Dep-Turing-Ln":
                est_dp = Estimator.dep_turing_line(profile_sts)
                output["est_dp_Dep-Turing-Ln"] = est_dp
            if estimator == "Good-Turing-Bb":
                est_dp = Estimator.good_turing_bb(profile_sts)
                output["est_dp_Good-Turing-Bb"] = est_dp
            if estimator == "Dep-Turing-Bb":
                est_dp = Estimator.dep_turing_bb(profile_sts)
                output["est_dp_Dep-Turing-Bb"] = est_dp
            if estimator == "Dep-Turing-Bb-Extend-Intra":
                est_dp = Estimator.dep_turing_bb_extend(
                    profile_sts, self.program.inter_cfg.must_together_intra
                )
                output["est_dp_Dep-Turing-Bb-Extend-Intra"] = est_dp
            if estimator == "Dep-Turing-Bb-Extend-Inter":
                est_dp = Estimator.dep_turing_bb_extend(
                    profile_sts, self.program.inter_cfg.must_together_inter
                )
                output["est_dp_Dep-Turing-Bb-Extend-Inter"] = est_dp
            logger.debug(f"Estimated DP: {est_dp}, True DP: {true_dp}")

        logger.setLevel(logging.INFO)
        Estimator.set_log_level(logging.INFO)
        return output

    def experiment_debug(
        self,
        expr_config: Dict[str, int | float | str],
        estimators: List[str],
        debug: bool = False,
    ) -> Tuple[
        List[Execution],
        Dict[Tuple[Tuple[str, str, int], ...], int],
        Dict[str, float],
    ]:
        """
        Similar to experiment_one, but return more detailed data for debugging.
        Returns:
            train_executions: The list of training executions.
            profile_st_frequency: The frequency of stack traces in the profiling set.
            output: The output dictionary containing the results.
        """
        if debug:
            logger.setLevel(logging.DEBUG)
            Estimator.set_log_level(logging.DEBUG)
        output: Dict[str, float] = self.get_default_output()
        train_executions = self.get_train_data(expr_config)
        train_timeunits, train_covered_bb, true_dp = self.train_stats(
            train_executions
        )
        output["train_runs"] = len(train_executions)
        output["train_timeunits"] = train_timeunits
        output["train_covered_bb"] = len(train_covered_bb)
        output["true_dp"] = true_dp

        logger.debug(
            f"Estimating using Dependent-Turing on all training executions ({len(train_executions)} runs)..."
        )
        output["est_dp_Dep-Turing-Exec"] = Estimator.dep_turing_exec(
            train_executions
        )
        logger.debug(
            f"Estimated DP: {output['est_dp_Dep-Turing-Exec']}, True DP: {true_dp}"
        )

        # sample one stack trace from each training execution
        profile_sts = {}
        for exec_idx, execution in enumerate(train_executions):
            offset = np.random.randint(0, execution.length)
            st = execution.get_ith_stack(offset)
            if exec_idx % 100 == 0:
                logger.debug(
                    f"Sampled stack trace {exec_idx} at offset {offset}: {st}"
                )
            assert (
                st is not None
            ), f"Stack trace is None for execution {exec_idx} at offset {offset}"
            if (
                train_st_depth := int(expr_config.get("train_st_depth", 0))
            ) > 0:
                st = st[-train_st_depth:]  # keep only the last n stack frames
                if exec_idx % 100 == 0:
                    logger.debug(f"Stack trace after depth reduction: {st}")
            if st not in profile_sts:
                profile_sts[st] = []
            profile_sts[st].append((exec_idx, offset))
        profile_timeunits = len(train_executions)
        profile_covered_bb = set()
        for st in profile_sts.keys():
            for func, bb, _ in st:
                profile_covered_bb.add((func, bb))
        profile_executions = train_executions
        output["profile_runs"] = len(profile_executions)
        output["profile_timeunits"] = profile_timeunits
        output["profile_covered_bb"] = len(profile_covered_bb)
        logger.debug(
            f"Profiling coverage: {len(profile_covered_bb)} / {len(self.program.get_total_bbs())}"
        )
        logger.debug(
            f"Estimating using line-based and bb-based estimators on {profile_timeunits} sampled stack traces..."
        )
        assert (
            self.program.inter_cfg is not None
        ), "inter_cfg must be set in the program for Dependent-Turing estimators"
        for estimator in estimators:
            if estimator == "Good-Turing-Ln":
                est_dp = Estimator.good_turing_line(profile_sts)
                output["est_dp_Good-Turing-Ln"] = est_dp
            if estimator == "Dep-Turing-Ln":
                est_dp = Estimator.dep_turing_line(profile_sts)
                output["est_dp_Dep-Turing-Ln"] = est_dp
            if estimator == "Good-Turing-Bb":
                est_dp = Estimator.good_turing_bb(profile_sts)
                output["est_dp_Good-Turing-Bb"] = est_dp
            if estimator == "Dep-Turing-Bb":
                est_dp = Estimator.dep_turing_bb(profile_sts)
                output["est_dp_Dep-Turing-Bb"] = est_dp
            if estimator == "Dep-Turing-Bb-Extend-Intra":
                est_dp = Estimator.dep_turing_bb_extend(
                    profile_sts, self.program.inter_cfg.must_together_intra
                )
                output["est_dp_Dep-Turing-Bb-Extend-Intra"] = est_dp
            if estimator == "Dep-Turing-Bb-Extend-Inter":
                est_dp = Estimator.dep_turing_bb_extend(
                    profile_sts, self.program.inter_cfg.must_together_inter
                )
                output["est_dp_Dep-Turing-Bb-Extend-Inter"] = est_dp
            logger.debug(f"Estimated DP: {est_dp}, True DP: {true_dp}")
        logger.setLevel(logging.INFO)
        Estimator.set_log_level(logging.INFO)
        return train_executions, profile_sts, output

    def get_logscale_range(self, end: int) -> List[int]:
        """
        Get [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 20, 30, ..., end]
        """
        assert end > 0, "end must be positive"
        logscale_range = []
        exp = 0
        while True:
            for i in range(1, 10):
                val = i * (10**exp)
                if val > end:
                    return logscale_range
                logscale_range.append(val)
            exp += 1
        return logscale_range

    def experiment_incremental(
        self,
        estimators: List[str],
        train_st_depth: int = 0,
        debug: bool = False,
    ) -> pd.DataFrame:
        """
        Randomly order the executions, and
        """
        if debug:
            logger.setLevel(logging.DEBUG)
            Estimator.set_log_level(logging.DEBUG)
        random_idxs = np.random.permutation(self.num_total_runs)
        ordered_executions = [self.executions[idx] for idx in random_idxs]
        ordered_sts = []
        for exec_idx, execution in zip(random_idxs, ordered_executions):
            offset = np.random.randint(0, execution.length)
            st = execution.get_ith_stack(offset)
            assert (
                st is not None
            ), f"Stack trace is None for execution {exec_idx} at offset {offset}"
            if train_st_depth > 0:
                st = st[-train_st_depth:]  # keep only the last n stack frames
            ordered_sts.append((st, exec_idx, offset))

        output_list = []
        for i in self.get_logscale_range(len(ordered_sts)):
            logger.info(f"Incremental step {i}/{len(ordered_sts)}")
            train_executions = ordered_executions[:i]
            train_timeunits, train_covered_bb, true_dp = self.train_stats(
                train_executions
            )
            output: Dict[str, float] = self.get_default_output()
            output["train_runs"] = len(train_executions)
            output["train_timeunits"] = train_timeunits
            output["train_covered_bb"] = len(train_covered_bb)
            output["true_dp"] = true_dp
            output["est_dp_Dep-Turing-Exec"] = Estimator.dep_turing_exec(
                train_executions
            )
            profile_sts = {}
            for st, exec_idx, offset in ordered_sts[:i]:
                if st not in profile_sts:
                    profile_sts[st] = []
                profile_sts[st].append((exec_idx, offset))
            profile_timeunits = i
            profile_covered_bb = set()
            for st in profile_sts.keys():
                for func, bb, _ in st:
                    profile_covered_bb.add((func, bb))
            profile_executions = train_executions
            output["profile_runs"] = len(profile_executions)
            output["profile_timeunits"] = profile_timeunits
            output["profile_covered_bb"] = len(profile_covered_bb)
            assert (
                self.program.inter_cfg is not None
            ), "inter_cfg must be set in the program for Dependent-Turing estimators"
            for estimator in estimators:
                if estimator == "Good-Turing-Ln":
                    est_dp = Estimator.good_turing_line(profile_sts)
                    output["est_dp_Good-Turing-Ln"] = est_dp
                if estimator == "Dep-Turing-Ln":
                    est_dp = Estimator.dep_turing_line(profile_sts)
                    output["est_dp_Dep-Turing-Ln"] = est_dp
                if estimator == "Good-Turing-Bb":
                    est_dp = Estimator.good_turing_bb(profile_sts)
                    output["est_dp_Good-Turing-Bb"] = est_dp
                if estimator == "Dep-Turing-Bb":
                    est_dp = Estimator.dep_turing_bb(profile_sts)
                    output["est_dp_Dep-Turing-Bb"] = est_dp
                if estimator == "Dep-Turing-Bb-Extend-Intra":
                    est_dp = Estimator.dep_turing_bb_extend(
                        profile_sts, self.program.inter_cfg.must_together_intra
                    )
                    output["est_dp_Dep-Turing-Bb-Extend-Intra"] = est_dp
                if estimator == "Dep-Turing-Bb-Extend-Inter":
                    est_dp = Estimator.dep_turing_bb_extend(
                        profile_sts, self.program.inter_cfg.must_together_inter
                    )
                    output["est_dp_Dep-Turing-Bb-Extend-Inter"] = est_dp
            output_list.append(output)
        logger.setLevel(logging.INFO)
        Estimator.set_log_level(logging.INFO)
        return pd.DataFrame(output_list)
