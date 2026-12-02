"""Independent dimensions for an already complete global physical member set."""

from dataclasses import replace

from .template_common_output import CommonHOutput
from .template_output import common_h_output_footprint
from .template_photo_frame_output_size import NativeCommonOutputSizeProof, NativeSourceOutputSizeAssessment


def size_global_common_output(original, assessment):
    """Resize all original slots without changing any physical member or authority."""
    if (not isinstance(original,CommonHOutput) or original.photo_frame_cross is not None
            or original.native_photo_output_size_proof is not None or original.failure is not None
            or len(original.output_footprints)!=original.output_slot_count
            or not isinstance(assessment,NativeSourceOutputSizeAssessment) or assessment.proof is None):
        raise ValueError('global common dimensions require the complete unchanged original output and independent proof')
    proof=NativeCommonOutputSizeProof(original.placement_id,
        tuple(placement.placement_id for placement in original.placements),assessment.proof)
    outputs=tuple(common_h_output_footprint(original.placements,output.members,
        native_photo_output_size_proof=proof) for output in original.output_footprints)
    return replace(original,output_footprints=outputs,native_photo_output_size_proof=proof)
