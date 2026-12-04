"""Complete support membership preserves diagnostics and existing global rules."""

from dataclasses import replace
import unittest

from tools.tests.cross_fixture_support import aspect_input, binding, native_coarse_fixture, template
from tools.tests.output_fixture_support import registration
from x5crop.detection.photo_geometry.model import BoundaryRole
from x5crop.detection.photo_geometry.template_common_output import common_h_fit_members
from x5crop.detection.photo_geometry.template_cross import fit_template_cross
from x5crop.detection.photo_geometry.template_cross_model import (
    CrossFailureKind, CrossFitGroup, CrossFitStatus, CrossLineProjectionBasis, CrossRetainedProposalBasis,
)
from x5crop.detection.photo_geometry.template_cross_output_membership import (
    complete_enclosing_output_members, complete_scoped_enclosing_output_members,
)


class ScopedEnclosingOutputMembershipContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        original = native_coarse_fixture()[2]
        cls.cross = replace(original, status=CrossFitStatus.UNRESOLVED, winner_basis=None,
            failure_kind=CrossFailureKind.PHYSICAL_GROUP_UNAVAILABLE, reason='no formal aperture group',
            support_output_eligible=True)
        cls.aperture = fit_template_cross(aspect_input(
            template=replace(template(), template_id=original.template_id), fixed_height_px=240.0,
            top_bindings=(binding(BoundaryRole.TOP, 'scope-member:top', 30.0),),
            bottom_bindings=(binding(BoundaryRole.BOTTOM, 'scope-member:bottom', 270.0),),
        )).best

    def test_complete_empty_ap_set_reuses_every_original_support(self):
        self.assertFalse(self.cross.fit_groups or self.cross.conditional_fit_groups)
        self.assertGreater(len(self.cross.enclosing_support_fits), 1)
        self.assertIs(complete_scoped_enclosing_output_members(self.cross), self.cross.enclosing_support_fits)
        self.assertEqual(common_h_fit_members(self.cross, registration())[0],
                         complete_enclosing_output_members(self.cross))

    def test_retained_aperture_diagnostic_remains_unresolved_and_unpromoted(self):
        review = replace(self.aperture, line_projection_basis=CrossLineProjectionBasis.RETAINED_REVIEW_STATISTICAL_FIT)
        cross = replace(self.cross, best=review,
            retained_proposal_basis=CrossRetainedProposalBasis.OUTERMOST_ADMISSIBLE_REGISTERED_ROLE_PAIR)
        members = complete_scoped_enclosing_output_members(cross)
        self.assertIs(members, cross.enclosing_support_fits)
        self.assertIs(cross.best, review)
        self.assertNotIn(review, members)
        self.assertEqual(cross.status, CrossFitStatus.UNRESOLVED)
        self.assertEqual(cross.failure_kind, CrossFailureKind.PHYSICAL_GROUP_UNAVAILABLE)
        self.assertEqual(cross.receipt, self.cross.receipt)

    def test_nonempty_unqualified_ap_group_blocks_the_scoped_extension(self):
        group = CrossFitGroup(self.aperture, False)
        cross = replace(self.cross, fit_groups=(group,))
        self.assertIsNone(complete_scoped_enclosing_output_members(cross))
        # The global predicate retains exactly its existing broader contract.
        self.assertIs(complete_enclosing_output_members(cross), cross.enclosing_support_fits)
        conditional = replace(cross, conditional_fit_groups=(group,))
        self.assertIsNone(complete_scoped_enclosing_output_members(conditional))

    def test_independently_supported_ap_group_blocks_both_support_shortcuts(self):
        cross = replace(self.cross, fit_groups=(CrossFitGroup(self.aperture, True),))
        self.assertIsNone(complete_enclosing_output_members(cross))
        self.assertIsNone(complete_scoped_enclosing_output_members(cross))

    def test_missing_permission_or_support_prefix_cannot_be_published(self):
        self.assertIsNone(complete_scoped_enclosing_output_members(
            replace(self.cross, support_output_eligible=False)))
        with self.assertRaises(ValueError):
            replace(self.cross, enclosing_support_fits=self.cross.enclosing_support_fits[:1])
        with self.assertRaises(TypeError):
            complete_scoped_enclosing_output_members(object())

    def test_complete_original_registration_remains_a_caller_requirement(self):
        self.assertIsNotNone(complete_scoped_enclosing_output_members(self.cross))
        self.assertIsNone(common_h_fit_members(self.cross, replace(registration(), membership=None)))
        self.assertIsNone(common_h_fit_members(self.cross,
            replace(registration(), local_refinement_scope_count=1)))


if __name__ == '__main__':
    unittest.main()
