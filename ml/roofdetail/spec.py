"""Single contract for the close-up roof reader (image axes: right, down)."""
GSD = .15
SIZE = 384
CHANNELS = ("roof", "fold", "step", "slope_x", "slope_y", "object", "rim", "tank", "solar_panel", "skylight", "structure", "equipment")
N_CHANNELS = len(CHANNELS)
ROOF, FOLD, STEP, SLOPE_X, SLOPE_Y, OBJECT, RIM, TANK, SOLAR_PANEL, SKYLIGHT, STRUCTURE, EQUIPMENT = range(N_CHANNELS)
KINDS = tuple(range(TANK, EQUIPMENT + 1))
LOGITS = tuple(i for i in range(N_CHANNELS) if i not in (SLOPE_X, SLOPE_Y))
ALL_BITS = (1 << N_CHANNELS) - 1
OBJECT_BITS = sum(1 << i for i in (OBJECT, RIM, *KINDS))
SLOPE_BITS = (1 << SLOPE_X) | (1 << SLOPE_Y)
def bit(channel):
    return 1 << channel
