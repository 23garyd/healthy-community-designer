"""Analysis parameters that are *decisions*, not implementation details.

Each constant cites the decision record that set it. Change the record first.
"""

#: Smallest park that counts toward access (criterion 1) and the smallest assembled
#: site that counts as supply. Decision 0007 (2026-09-28): 0.5 ha — excludes tot-lots and
#: community gardens, keeps small neighbourhood parks.
MIN_PARK_HA = 0.5

#: NRPA pocket-park floor — reported for context, not used as a threshold.
POCKET_PARK_HA = 0.1
#: NRPA neighbourhood-park floor — reported for context.
NEIGHBOURHOOD_PARK_HA = 2.0

#: Euclidean access distance until M2 network walk-sheds replace it (upper bound).
WALK_M_EUCLIDEAN = 400

#: Gap closed when assembling adjacent parcels (surveying slivers, not streets).
SLIVER_M = 1.0
