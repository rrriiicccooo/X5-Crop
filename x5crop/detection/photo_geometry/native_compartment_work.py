"""Pay for native source measurements before installing their evidence."""

from dataclasses import dataclass
from enum import StrEnum


class NativeCompartmentStage(StrEnum):
    SOURCE_EXTERIOR = "source_exterior"
    GUARDED_PARTITION_PLAN = "guarded_partition_plan"
    FILM_REFERENCE = "film_reference"
    FILM_MATERIAL = "film_material"
    LEADING_MATERIAL = "leading_material"
    APERTURE_SCENES = "aperture_scenes"
    BASE_CROSS = "base_cross"
    BARRIER_REFERENCE = "barrier_reference"
    BARRIER_COLOR_INDEX_PLAN = "barrier_color_index_plan"
    BARRIER_COLOR_INDEX = "barrier_color_index"
    BARRIER_COLOR_INTERIOR = "barrier_color_interior"
    BARRIER_PLAN = "barrier_plan"
    BARRIER_COLOR_FILTER = "barrier_color_filter"
    BARRIER_COLOR_BOUNDARY = "barrier_color_boundary"
    BARRIERS = "barriers"
    APERTURE_COMPONENTS = "aperture_components"
    TERMINAL_CONTENT = "terminal_content"
    MATERIAL_FACE_PLAN = "material_face_plan"
    GUARDED_MATERIAL_FACE_MASK = "guarded_material_face_mask"
    MATERIAL_FACE_CORE = "material_face_core"
    MATERIAL_FACE_SAMPLE = "material_face_sample"
    GUARDED_SCENE_RAYS = "guarded_scene_rays"
    GUARDED_CONTOUR = "guarded_contour"
    GUARDED_FACE_PROJECTION = "guarded_face_projection"
    GUARDED_FLANKS = "guarded_flanks"
    MATERIAL_FACE_WIDTH = "material_face_width"
    INTERIOR_SCENE_PLAN = "interior_scene_plan"
    INTERIOR_SCENE_READ = "interior_scene_read"
    SOURCE_MEMBERSHIP = "source_membership"
    DIVIDER_SCENE_BOUNDS = "divider_scene_bounds"
    APERTURE_FRONT_TRACES = "aperture_front_traces"
    APERTURE_FRONT_NEIGHBORHOOD = "aperture_front_neighborhood"
    APERTURE_FRONT_SCENE = "aperture_front_scene"
    LEADING_ROLE_FRONT_PLAN = "leading_role_front_plan"
    LEADING_ROLE_FRONT_CELLS = "leading_role_front_cells"
    INTERIOR_SEPARATOR_PLAN = "interior_separator_plan"
    STOCK_EXTERIOR_PALETTE = "stock_exterior_palette"
    SEPARATOR_FACE_EXTENSION_PLAN = "separator_face_extension_plan"
    SEPARATOR_FACE_EXTENSION_READ = "separator_face_extension_read"
    STOCK_ENTRANCE = "stock_entrance"
    STOCK_STRIPE_PLAN = "stock_stripe_plan"
    STOCK_STRIP_PROFILE = "stock_strip_profile"
    STOCK_OPTICAL_PLAN = "stock_optical_plan"
    STOCK_OPTICAL_ORIGIN_PLAN = "stock_optical_origin_plan"
    STOCK_OPTICAL_REFERENCE = "stock_optical_reference"
    STOCK_OPTICAL_BRIDGE = "stock_optical_bridge"
    STOCK_OPTICAL_BRIDGE_RECHECK = "stock_optical_bridge_recheck"
    STOCK_OPTICAL_RAILS = "stock_optical_rails"
    STOCK_OPTICAL_TERMINALS = "stock_optical_terminals"
    STOCK_OPTICAL_TERMINAL_ATTACH = "stock_optical_terminal_attach"
    STOCK_OPTICAL_RIM_PLAN = "stock_optical_rim_plan"
    STOCK_OPTICAL_RIM = "stock_optical_rim"
    STOCK_OPTICAL_RIM_CONNECTION = "stock_optical_rim_connection"
    STOCK_OPTICAL_SCENE_APERTURE = "stock_optical_scene_aperture"
    STOCK_OPTICAL_COLLAR_PLAN = "stock_optical_collar_plan"
    STOCK_OPTICAL_COLLAR_READ = "stock_optical_collar_read"
    STOCK_OPTICAL_PREFIX = "stock_optical_prefix"
    SCANNER_SECTIONS = "scanner_sections"
    STOCK_CONNECTED_PREFIX = "stock_connected_prefix"
    STOCK_OPTICAL_ORDINAL_OUTPUT = "stock_optical_ordinal_output"
    STOCK_UNCLOSED_RGB = "stock_unclosed_rgb"
    TERMINAL_STOCK_PLAN = "terminal_stock_plan"
    TERMINAL_STOCK_SUFFIX = "terminal_stock_suffix"
    TERMINAL_STOCK_EXTERIOR_TRACES = "terminal_stock_exterior_traces"
    TERMINAL_STOCK_MEDIANS = "terminal_stock_medians"
    TERMINAL_STOCK_CONTACT = "terminal_stock_contact"
    TERMINAL_STOCK_COLOR = "terminal_stock_color"
    TERMINAL_STOCK_PHOTO = "terminal_stock_photo"
    TERMINAL_FULL_EXTERIOR = "terminal_full_exterior"
    CONTACT_STOCK_PLAN = "contact_stock_plan"
    CONTACT_STOCK_READ = "contact_stock_read"
    CONTACT_STOCK_COLOR = "contact_stock_color"
    CONTACT_CLIPPED_RAIL = "contact_clipped_rail"
    SCANNER_STOCK_OPPOSITE_END = "scanner_stock_opposite_end"
    SCANNER_STOCK_WALLS = "scanner_stock_walls"


@dataclass(frozen=True, slots=True)
class NativeCompartmentStepWork:
    stage: NativeCompartmentStage
    value_visit_bound: int
    live_byte_bound: int
    new_retained_byte_bound: int

    def __post_init__(self) -> None:
        if (not isinstance(self.stage, NativeCompartmentStage)
                or any(type(value) is not int or value < 0 for value in (
                    self.value_visit_bound, self.live_byte_bound, self.new_retained_byte_bound))
                or self.new_retained_byte_bound > self.live_byte_bound):
            raise ValueError("native aperture step requires bounded registered work")


@dataclass(frozen=True, slots=True)
class NativeCompartmentWork:
    source_id: str
    lane_id: str
    available_value_visits: int
    persistent_input_bytes: int
    maximum_temporary_bytes: int
    steps: tuple[NativeCompartmentStepWork, ...]
    retained_bytes: int

    def __post_init__(self) -> None:
        if (not self.source_id or not self.lane_id or not self.steps
                or any(type(value) is not int or value < 0 for value in (
                    self.available_value_visits, self.persistent_input_bytes,
                    self.maximum_temporary_bytes, self.retained_bytes))
                or any(not isinstance(step, NativeCompartmentStepWork) for step in self.steps)
                or self.value_visit_bound > self.available_value_visits
                or self.source_peak_bytes > self.maximum_temporary_bytes
                or self.steps[0].stage not in (NativeCompartmentStage.SOURCE_EXTERIOR, NativeCompartmentStage.GUARDED_PARTITION_PLAN,
                                               NativeCompartmentStage.LEADING_ROLE_FRONT_PLAN,
                                               NativeCompartmentStage.INTERIOR_SEPARATOR_PLAN,
                                               NativeCompartmentStage.STOCK_EXTERIOR_PALETTE, NativeCompartmentStage.STOCK_OPTICAL_PLAN,
                                               NativeCompartmentStage.TERMINAL_STOCK_PLAN,
                                               NativeCompartmentStage.SCANNER_STOCK_OPPOSITE_END,
                                               NativeCompartmentStage.CONTACT_STOCK_PLAN,
                                               NativeCompartmentStage.SEPARATOR_FACE_EXTENSION_PLAN)):
            raise ValueError("native aperture source work exceeded its shared reserve")
        prior = 0
        for step in self.steps:
            prior += step.new_retained_byte_bound
            if step.live_byte_bound < prior:
                raise ValueError("native aperture work omitted live earlier measurements")
        if self.retained_bytes not in {0, prior}:
            raise ValueError("native aperture work lost its complete storage reservation")

    @property
    def value_visit_bound(self) -> int:
        return sum(step.value_visit_bound for step in self.steps)

    @property
    def source_peak_bytes(self) -> int:
        return self.persistent_input_bytes + max(step.live_byte_bound for step in self.steps)


class NativeCompartmentBudget:
    """Sequential reads share one source cap, including unsuccessful reads."""

    def __init__(self, source_id, lane_id, *, available_value_visits, persistent_input_bytes,
                 maximum_temporary_bytes):
        self.source_id = source_id
        self.lane_id = lane_id
        self.available_value_visits = available_value_visits
        self.persistent_input_bytes = persistent_input_bytes
        self.maximum_temporary_bytes = maximum_temporary_bytes
        self.remaining_visits = available_value_visits
        self.retained_bytes = 0
        self.steps = []
        self.exhausted = False

    @property
    def remaining_bytes(self) -> int:
        return max(0, self.maximum_temporary_bytes - self.persistent_input_bytes - self.retained_bytes)

    def reserve(self, stage, visits, temporary, *, retain=0) -> bool:
        if visits > self.remaining_visits or temporary > self.remaining_bytes:
            self.exhausted = True
            return False
        step = NativeCompartmentStepWork(stage, visits, self.retained_bytes + temporary, retain)
        self.steps.append(step)
        self.remaining_visits -= visits
        self.retained_bytes += retain
        return True

    def work(self, retained_bytes) -> NativeCompartmentWork | None:
        if not self.steps:
            return None
        return NativeCompartmentWork(self.source_id, self.lane_id, self.available_value_visits,
                                     self.persistent_input_bytes, self.maximum_temporary_bytes,
                                     tuple(self.steps), retained_bytes)
