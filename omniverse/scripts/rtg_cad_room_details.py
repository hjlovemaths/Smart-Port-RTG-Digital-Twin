"""Cladding and service equipment for the two lower CAD gantry rooms (millimetres)."""
from math import cos, pi, sin, tau

from rtg05_cad_finishes import BLACK, BRUSHED, GLASS, MACHINE, PANEL, ROOM, STEEL, YELLOW


class Wall:
    """Face coordinates are horizontal, up and out from the original CAD wall."""

    def __init__(self, group, origin, normal):
        self.group = group
        self.origin = origin
        self.nx, self.nz = normal

    def point(self, u, v, depth):
        x, y, z = self.origin
        return (x + self.nz*u + self.nx*depth, y + v, z - self.nx*u + self.nz*depth)

    def box(self, name, mat, u, v, depth, width, height, thickness):
        size = (width, height, thickness) if self.nz else (thickness, height, width)
        self.group.box(name, mat, self.point(u, v, depth), size)

    def bar(self, name, mat, a, b, radius, sides=12):
        self.group.rod(name, mat, self.point(*a), self.point(*b), radius, sides)

    def mesh(self, name, mat, pts, faces):
        self.group.mesh(name, mat, [self.point(*p) for p in pts], faces)


def cladding(wall, width, height, bays):
    # Slightly folded panel edges leave the original saddle and portal legs visible.
    pitch = width / bays
    for i in range(bays):
        wall.box("EnclosurePanels", ROOM, (i + .5)*pitch - width/2, height/2, 2.5,
                 pitch-5, height-8, 5)
    wall.box("Eaves", PANEL, 0, height-18, 11, width, 36, 22)
    wall.box("Sill", STEEL, 0, 18, 8, width, 36, 16)


def lever(wall, u, v, base):
    wall.box("LatchEscutcheons", MACHINE, u, v, base+4, 40, 90, 8)
    wall.bar("DoorLevers", BRUSHED, (u,v,base+6), (u,v,base+44), 9)
    wall.bar("DoorLevers", BRUSHED, (u-73,v-12,base+44), (u,v,base+44), 9)


def access_door(wall, center, sill):
    width, height = 860, 1970
    mid = sill + height/2
    wall.box("DoorFrames", STEEL, center, mid, 13, width+76, height+58, 26)
    wall.box("DoorGaskets", BLACK, center, mid, 29, width+22, height+20, 9)
    wall.box("PersonnelDoors", PANEL, center, mid, 41, width, height, 21)
    wall.box("WindowSeals", BLACK, center, sill+1440, 57, 336, 450, 14)
    wall.box("InspectionWindows", GLASS, center, sill+1440, 65, 302, 416, 5)
    for offset in (270, 1000, 1680):
        wall.bar("DoorHinges", BRUSHED, (center-width/2+8,sill+offset,57),
                 (center-width/2+8,sill+offset+108,57), 13)
    lever(wall, center+width/2-84, sill+915, 51)


def slats(wall, name, mat, u, v, width, height, n, base):
    """Folded rain blades overlap in elevation. Open channels remain between blades."""
    wall.box(name+"Casing", STEEL, u, v, base+12, width, height, 24)
    wall.box(name+"Recess", BLACK, u, v, base+26, width-38, height-38, 8)
    pitch = (height-64)/n
    for k in range(n):
        top = v-height/2+32+(k+1)*pitch
        a, b = base+30, base+73
        profile = ((top,a), (top-pitch*.58,b), (top-pitch*.58-7,b), (top-7,a))
        pts = [(x, y, depth) for x in (u-width/2+24, u+width/2-24) for y,depth in profile]
        wall.mesh(name+"Blades", mat, pts,
                  ((3,2,1,0),(4,5,6,7),(0,1,5,4),(1,2,6,5),(2,3,7,6),(3,0,4,7)))
    # The hood overlaps the recess and is bolted back to the room skin.
    wall.box(name+"Hood", PANEL, u, v+height/2+10, base+42, width+52, 20, 84)
    wall.box(name+"DripEdge", PANEL, u, v+height/2-5, base+79, width+52, 24, 10)


def caution_flash(wall, u, v, base):
    """A small high-voltage placard on the cable access panel."""
    boundary = ((-73,-48),(73,-48),(0,76))
    wall.mesh("ElectricalWarning", BLACK, [(u+x,v+y,base) for x,y in boundary], ((0,1,2),))
    wall.mesh("ElectricalWarning", YELLOW, [(u+x*.83,v+y*.83,base+1) for x,y in boundary], ((0,1,2),))
    flash = ((8,42),(-19,2),(-3,2),(-10,-24),(21,12),(4,12))
    wall.mesh("ElectricalWarning", BLACK, [(u+x,v+y,base+2) for x,y in flash], ((0,1,2,3,4,5),))


def electrical_room(gantry):
    # Mesh_3 contains the enclosure, its recessed mounting feet and both legs.
    # Only the walls above the feet, between X=7675 and 12025, are clad.
    g = gantry.group("ElectricalRoom", "电气房", (9850,4925,-10592.5))
    front = Wall(g,(9850,4925,-11900),(0,-1))
    back = Wall(g,(9850,4925,-9285),(0,1))
    door = Wall(g,(7675,4925,-10592.5),(-1,0))
    end = Wall(g,(12025,4925,-10592.5),(1,0))
    for wall,width,bays in ((front,4350,5),(back,4350,5),(door,2615,3),(end,2615,3)):
        cladding(wall,width,2425,bays)
    # Service doors share an outer folded frame and meet at a sealed centre seam.
    frame_u, frame_v = 345, 1185
    front.box("SwitchgearFrame", STEEL, frame_u,frame_v,16, 1855,1840,28)
    front.box("SwitchgearSeals", BLACK, frame_u,frame_v,32, 1818,1808,9)
    for side in (-1,1):
        u = frame_u + side*450
        front.box("SwitchgearDoors", PANEL, u,frame_v,48, 888,1782,25)
        for v in (435,1115,1795):
            front.bar("CabinetHinges", BRUSHED, (u+side*429,v,60),(u+side*429,v+100,60), 11)
        lever(front, u-side*334, 1120, 60)
    caution_flash(front,frame_u+445,1590,61)
    # A filtered intake, with a separate discharge on the inner face.
    slats(front,"Intake", PANEL, -1380,1250,1040,1170,12,5)
    slats(back,"AirOutlet", PANEL, 1340,1590,980,570,7,5)
    # The supplier's left-end landing is 455 mm below the room floor. Three
    # steel treads fit on the original X=6850..7675 platform, toward its outer edge.
    door_center = -822.5  # -11415 in CAD Z
    access_door(door,door_center,43)
    for index, distance in enumerate((500,285,80)):
        rise = (index+1)*455/3
        length = 216 if index<2 else 160
        bottom = -455
        door.box("StairCheeks", STEEL, door_center-433,bottom+rise/2,distance, 11,rise,length)
        door.box("StairCheeks", STEEL, door_center+433,bottom+rise/2,distance, 11,rise,length)
        door.box("LandingSteps", STEEL, door_center,bottom+rise-12,distance, 880,24,length)
        door.box("StepNosing", MACHINE, door_center,bottom+rise+1,distance+length/2-24, 850,2,32)


def cooling_fan(wall,u,v,base):
    """Axial radiator fan with pitched blades behind a raised wire guard."""
    radius = 397
    wall.bar("FanRecess", BLACK, (u,v,base),(u,v,base+12),radius+33,48)
    for blade in range(7):
        angle = tau*blade/7
        # Bent sheet profiles are deliberately visible through the open wire cage.
        polar = ((85,-.20,17),(315,-.46,18),(368,-.18,29),(342,.10,43),(95,.27,39))
        pts = [(u+r*cos(angle+delta),v+r*sin(angle+delta),base+d) for r,delta,d in polar]
        wall.mesh("FanBlades", MACHINE, pts, ((0,1,2),(0,2,3),(0,3,4)))
    wall.bar("FanHub", BRUSHED, (u,v,base+14),(u,v,base+54),93,32)
    for ring in (155,235,315,390):
        nodes = [(u+ring*cos(tau*i/36),v+ring*sin(tau*i/36),base+66) for i in range(36)]
        for a,b in zip(nodes,nodes[1:]+nodes[:1]):
            wall.bar("FanGuard", STEEL, a,b,6,6)
    for i in range(6):
        a=tau*i/6+pi/6
        x,y=cos(a),sin(a)
        wall.bar("GuardSpokes", STEEL, (u+88*x,v+88*y,base+65),
                 (u+412*x,v+412*y,base+65),6,8)
        wall.bar("GuardFeet", STEEL, (u+412*x,v+412*y,base+10),
                 (u+412*x,v+412*y,base+65),8,8)


def power_room(gantry):
    g = gantry.group("PowerRoom", "动力房", (10050,4330,13200))
    front = Wall(g,(10050,4330,14070),(0,1))
    back = Wall(g,(10050,4330,12330),(0,-1))
    door = Wall(g,(8450,4330,13200),(-1,0))
    end = Wall(g,(11650,4330,13200),(1,0))
    for wall,width,bays in ((front,3200,3),(back,3200,3),(door,1740,2),(end,1740,2)):
        cladding(wall,width,2650,bays)
    access_door(door,0,48)
    # Split the long cooling opening around a structural mullion. The blades
    # have enough relief to read independently in a side view of the gantry.
    for u in (-1115,-478):
        slats(front,"Radiator", STEEL, u,1380,613,1660,15,5)
    front.box("EngineAccessFrame", STEEL, 718,1330,17, 1395,1790,30)
    front.box("EngineAccessGasket", BLACK, 718,1330,35, 1364,1752,9)
    front.box("EngineAccessPanel", ROOM, 718,1330,46, 1342,1730,18)
    cooling_fan(front,718,1560,55)
    for side in (-1,1):
        for v in (610,2020):
            front.bar("HatchFasteners", BRUSHED,(718+side*595,v,55),
                      (718+side*595,v,70),18,6)
    lever(front,755,820,55)
    slats(end,"GeneratorOutlet", PANEL,0,1540,1030,1000,11,5)


def add_room_details(gantry, trolley):
    """Both equipment rooms are fixed to the portal, across the two wheel tracks."""
    electrical_room(gantry)
    power_room(gantry)
