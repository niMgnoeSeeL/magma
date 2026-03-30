from dataclasses import dataclass
from typing import Set, Optional

@dataclass
class Cluster:
    lv: int # 1: basicblock 2: intra, 3: inter
    idx: int
    size: int = 0
    # lower: Optional[Set["Cluster"]] = None  # Not needed
    higher: Optional["Cluster"] = None

    def __hash__(self):
        return hash((self.lv, self.idx))
