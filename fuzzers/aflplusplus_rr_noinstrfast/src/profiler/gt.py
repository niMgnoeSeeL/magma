import logging
from dataclasses import dataclass
from typing import Dict, List, Tuple, Any, Optional, Set, cast
import networkx as nx
from collections import defaultdict

from cluster import Cluster
from perf import PerfData


logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("__main__")


@dataclass
class GoodTuringLv:
    # this is a new version of Good-Turing estimation working on the incidence
    # data, i.e., each sample is a set of species.
    # we use the concept of the singleton clusters, which are the singletons
    # that appears together in the sample.
    sgt_clusts: List[Set[int]]
    sgts: Dict[int, Set[int]]
    seens: Set[int]

    @classmethod
    def create(cls) -> "GoodTuringLv":
        return cls(sgt_clusts=[], sgts=defaultdict(set), seens=set())

    def update_from_incidence_data(self, lochashs: List[int]) -> None:
        if len(lochashs) == 0:
            return
        new_clust = set()
        for loc_idx in lochashs:
            if loc_idx in self.seens:
                if loc_idx in self.sgts:
                    # Remove the loc_idx from sgts and sgt_clusts
                    cluster_of_sp = self.sgts.get(loc_idx)
                    if cluster_of_sp is not None:
                        cluster_of_sp.discard(loc_idx)
                        if len(cluster_of_sp) == 0:
                            try:
                                self.sgt_clusts.remove(cluster_of_sp)
                            except ValueError:
                                pass
                        del self.sgts[loc_idx]
            else:
                self.seens.add(loc_idx)
                new_clust.add(loc_idx)
        if new_clust:
            self.sgt_clusts.append(new_clust)
            for loc_idx in new_clust:
                self.sgts[loc_idx] = new_clust

    def get_stats(self) -> List[int]:
        return [len(self.seens), len(self.sgts), len(self.sgt_clusts)]


def get_other_clusters_must_exec(
    cluster_higher: Cluster,
    MEG: nx.DiGraph,
    des_cache: Dict[Cluster, Set[Cluster]],
    covered_cache: Dict[str, Set[Cluster]],
) -> Set[Cluster]:
    if cluster_higher in covered_cache["2+"]:
        return set()  # no need to add more of these
    if cluster_higher not in des_cache:
        reachables = nx.descendants(MEG, cluster_higher)
        reachables.add(cluster_higher)
        des_cache[cluster_higher] = reachables
    else:
        reachables = des_cache[cluster_higher]
    for c in reachables:
        if c in covered_cache["1+"]:
            covered_cache["2+"].add(c)
        else:
            covered_cache["1+"].add(c)
    return reachables
    # or this?
    # return {c for c in reachables if c not in covered_cache['2+']}


@dataclass
class GoodTuringManager:
    N: int
    n_stacktraces: int  # number of stacktraces processed
    n_loc: int  # number of locations processed (duplicated counts)
    # (bb-lv, intra-lv, inter-lv)
    gt_per_lv: Dict[str, GoodTuringLv]
    must_exist: bool
    loc2bb: Optional[Dict[str, Dict[int, Cluster]]]
    MEG_intra: Optional[nx.DiGraph]
    MEG_inter: Optional[nx.DiGraph]
    des_cache: Optional[Dict[Cluster, Set[Cluster]]]
    covered_cache: Optional[Dict[str, Set[Cluster]]]

    @classmethod
    def create(cls) -> "GoodTuringManager":
        gt_per_lv = {"none": GoodTuringLv.create()}
        # return cls(N=0, must_exec_obj=None, gt_per_lv=gt_per_lv)
        return cls(
            N=0,
            n_stacktraces=0,
            n_loc=0,
            gt_per_lv=gt_per_lv,
            must_exist=False,
            loc2bb=None,
            MEG_intra=None,
            MEG_inter=None,
            des_cache=None,
            covered_cache=None,
        )

    def set_must_exec_obj(self, must_exec_obj: Dict[str, Any]) -> None:
        self.must_exist = True
        self.loc2bb: Dict[str, Dict[int, Cluster]] = must_exec_obj["loc2bb"]
        self.MEG_intra = must_exec_obj["MEG_intra"]
        self.MEG_inter = must_exec_obj["MEG_inter"]
        for lv in ["bb", "intra", "inter"]:
            self.gt_per_lv[lv] = GoodTuringLv.create()

    def choose_lv(self, lv: str) -> None:
        # drop other lv but only 'lv'
        for k in list(self.gt_per_lv.keys()):
            if k != lv:
                del self.gt_per_lv[k]

    def update_from_incidence_data(self, perfsmps: List[PerfData]) -> None:
        self.N += 1
        self.n_stacktraces += len(perfsmps)
        if not self.must_exist:
            raise NotImplementedError
        else:
            logger.debug("must_exec_obj is set; using must_exec_dict")
            logger.debug("loc to idx mapping")
            loc2bb = cast(Dict[str, Dict[int, Cluster]], self.loc2bb)
            MEG_intra = cast(nx.DiGraph, self.MEG_intra)
            MEG_inter = cast(nx.DiGraph, self.MEG_inter)
            if self.des_cache is None:
                self.des_cache = {}
            if self.covered_cache is None:
                self.covered_cache = {"1+": set(), "2+": set()}
            tracked_levels = {
                lv for lv in self.gt_per_lv if lv in {"bb", "intra", "inter"}
            }
            lochashs, clusters_per_lv = self._gather_cluster_data(
                perfsmps, loc2bb, tracked_levels
            )
            logger.debug(
                f"we have {len(lochashs)} samples after mapping to idx; dropping empty ones"
            )
            lvs = {"none": -1, "bb": 0, "intra": 1, "inter": 2}
            for lv, lv_idx in lvs.items():
                if lv not in self.gt_per_lv:
                    continue
                logger.debug(f"handling {lv} ({lv_idx=})")
                try:
                    if lv_idx == -1:
                        self.gt_per_lv["none"].update_from_incidence_data(
                            lochashs
                        )
                        continue
                    clusters_to_process = clusters_per_lv.get(lv, set())
                    if not clusters_to_process:
                        continue
                    clusters_extend_unique: Set[Cluster]
                    if lv == "bb":
                        clusters_extend_unique = clusters_to_process
                    else:
                        clusters_extend_unique = (
                            self._extend_clusters_with_must_exec(
                                clusters_to_process,
                                MEG_intra if lv == "intra" else MEG_inter,
                            )
                        )
                    lochashs_extend_unique = {
                        id(c) for c in clusters_extend_unique
                    }
                    self.gt_per_lv[lv].update_from_incidence_data(
                        sorted(lochashs_extend_unique)
                    )
                except Exception as e:
                    logger.error(f"Error processing lv={lv}: {e}")
                    exit(1)

    def _gather_cluster_data(
        self,
        perfsmps: List[PerfData],
        loc2bb: Optional[Dict[str, Dict[int, Cluster]]],
        tracked_levels: Set[str],
    ) -> Tuple[List[int], Dict[str, Set[Cluster]]]:
        assert loc2bb is not None

        lochashs_unique: Set[int] = set()
        clusters_per_lv: Dict[str, Set[Cluster]] = {
            lv: set() for lv in tracked_levels if lv in {"bb", "intra", "inter"}
        }
        clusters_bb = clusters_per_lv.get("bb")
        clusters_intra = clusters_per_lv.get("intra")
        clusters_inter = clusters_per_lv.get("inter")
        for smp in perfsmps:
            if len(smp.stacktrace) == 0:
                continue
            for file, line in smp.stacktrace:
                self.n_loc += 1
                if line == 0:
                    continue
                file_map = loc2bb.get(file)
                if not file_map:
                    continue
                cluster_bb = file_map.get(line)
                if cluster_bb is None:
                    continue
                lochashs_unique.add(hash((file, line)))
                if clusters_bb is not None:
                    clusters_bb.add(cluster_bb)
                if clusters_intra is not None:
                    cluster_intra = cast(Cluster, cluster_bb.higher)
                    clusters_intra.add(cluster_intra)
                if clusters_inter is not None:
                    cluster_inter = cast(
                        Cluster, cast(Cluster, cluster_bb.higher).higher
                    )
                    clusters_inter.add(cluster_inter)
        return sorted(lochashs_unique), clusters_per_lv

    def _extend_clusters_with_must_exec(
        self,
        clusters_to_process: Set[Cluster],
        MEG: nx.DiGraph,
    ) -> Set[Cluster]:
        clusters_extend_unique: Set[Cluster] = set()
        des_cache = cast(Dict[Cluster, Set[Cluster]], self.des_cache)
        covered_cache = cast(Dict[str, Set[Cluster]], self.covered_cache)
        for cluster in clusters_to_process:
            clusters_extend_unique.update(
                get_other_clusters_must_exec(
                    cluster,
                    MEG,
                    des_cache,
                    covered_cache,
                )
            )
        return clusters_extend_unique

    def get_stats(self) -> Dict[str, Dict[str, int | float]]:
        ret = {}
        for lv in self.gt_per_lv:
            lv_stats = self.gt_per_lv[lv].get_stats()
            ret[lv] = {
                "cov": lv_stats[0],
                "phi1": lv_stats[1],
                "psi1": lv_stats[2],
                "p0": lv_stats[2] / self.N if self.N > 0 else 0,
            }
        return ret
