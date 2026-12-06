"""Keep ready order but place requests to preserve useful V100 capacity."""

from replay import OldestFit


class CandidatePlacement(OldestFit):
    def choose_node(self, demand):
        cpu, ram, v100 = demand
        fitting = (
            (node, free) for node, free in enumerate(self.free)
            if cpu <= free[0] and ram <= free[1] and v100 <= free[2]
        )
        if v100:
            # Put a V100 job on the tightest fitting node, preserving larger islands.
            selection = min(fitting, key=lambda item: (item[1][2], item[1][0], item[1][1], item[0]),
                            default=None)
        else:
            # CPU work uses nodes with fewer free V100s first, without reserving a node.
            selection = min(fitting, key=lambda item: (item[1][2], item[0]), default=None)
        return selection[0] if selection is not None else None
