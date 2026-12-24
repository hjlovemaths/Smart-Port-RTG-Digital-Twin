"""Fixed lock stations on the Waisi multipurpose trailer, in deck metres."""

# ISO lock spacings are shared by live trailer placement and CAD extension.
LOCK_PITCH = {20: 5.853, 40: 11.985}


# The cab is at -Y. Split 20s share the outer stations of the 40,
# leaving two distinct rows at the middle of the trailer.
OUTER = LOCK_PITCH[40] / 2
CENTERED = LOCK_PITCH[20] / 2
INNER = OUTER - LOCK_PITCH[20]
SHORT_SLOT_OFFSET = OUTER - CENTERED
ROWS = (-OUTER, -CENTERED, -INNER, INNER, CENTERED, OUTER)
RAISED = {
    'ISO40': (0, 5),
    'ISO20': (1, 4),
    'ISO20Front': (0, 2),
    'ISO20Rear': (3, 5),
    'ISO20Twin': (0, 2, 3, 5),
}
