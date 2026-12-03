"""Shared dimensions for the two waterfront AIV parking rows."""

BAY_ROW_FIRST_CENTERS_Y = (67.2, 162.2)
BAYS_PER_ROW = 12
BAY_PITCH_M = 4.4
BAY_WIDTH_M = 4.0
BAY_X_RANGE = (129.0, 147.0)
BAY_MARKING_WIDTH_M = 0.22
BAY_MARKING_Z_M = 0.155


def bay_center_y(row, index):
    return BAY_ROW_FIRST_CENTERS_Y[row] + index * BAY_PITCH_M
