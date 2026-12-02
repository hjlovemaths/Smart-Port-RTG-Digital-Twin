"""Coordinates of the continuous yard row and relocated service apron."""

from yard_coordinate_mapping import YARD_COLUMN_CENTERS_X, YARD_COLUMN_SPACING_X_M

EXTENSION_ROOT = "/World/PortYardExtension"
PUBLIC_AREA_ROOT = EXTENSION_ROOT + "/PublicServices"
PUBLIC_AREA_X_RANGE = (99., 441.)
PUBLIC_AREA_Y_RANGE = (452., 490.5)
PARKING_SHIFT_X = 16 * YARD_COLUMN_SPACING_X_M
PARKING_EDGE_X = 150.0 + PARKING_SHIFT_X
DECK_START_X = 92.5
DECK_Y_RANGE = (-10.25, 503.0)
FIRST_CENTER_X = max(YARD_COLUMN_CENTERS_X) + YARD_COLUMN_SPACING_X_M
EXTENSION_YARDS = {
    number: FIRST_CENTER_X + (number - 9) * YARD_COLUMN_SPACING_X_M for number in range(9, 25)
}
DECK_END_X = PARKING_EDGE_X
