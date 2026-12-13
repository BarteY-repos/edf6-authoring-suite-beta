from __future__ import annotations
# EDF6_MAP_STUDIO_BUILDING_STACK_CORE_R8_V1
from dataclasses import dataclass
import random

VALID_PATTERNS={'A_ONLY','CYCLE','RANDOM_SEEDED'}

@dataclass(frozen=True)
class StackEntry:
    role:str
    level:int
    variant:int
    z:float
    yaw_degrees:float


def build_stack_plan(*,levels:int,level_height:float,has_base:bool,middle_variants:int,has_top:bool,pattern:str='A_ONLY',seed:int=0,yaw_step_degrees:float=0.0):
    levels=int(levels);level_height=float(level_height);middle_variants=int(middle_variants);pattern=str(pattern)
    if levels<1:raise ValueError('Building Stack levels must be >= 1')
    if not (level_height>0.0):raise ValueError('Building Stack level height must be > 0')
    if middle_variants<0 or middle_variants>3:raise ValueError('Building Stack supports 0..3 middle variants')
    if pattern not in VALID_PATTERNS:raise ValueError(f'Unsupported Building Stack pattern: {pattern}')
    middle_needed=levels-(1 if has_base else 0)
    if middle_needed>0 and middle_variants<1:raise ValueError('A middle prototype is required for the requested number of levels')
    rows=[]
    if has_base:rows.append(StackEntry('BASE',0,-1,0.0,0.0))
    rng=random.Random(int(seed))
    for level in range(1 if has_base else 0,levels):
        if pattern=='A_ONLY' or middle_variants==1:variant=0
        elif pattern=='CYCLE':variant=(level-(1 if has_base else 0))%middle_variants
        else:variant=rng.randrange(middle_variants)
        rows.append(StackEntry('MIDDLE',level,variant,level*level_height,level*float(yaw_step_degrees)))
    if has_top:rows.append(StackEntry('TOP',levels,-1,levels*level_height,levels*float(yaw_step_degrees)))
    return rows
