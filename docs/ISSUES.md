# Issues

Made by `docs/features.py` from `docs/issues.json`.

69 fixed, 5 open.

| | Status | Kind | Where | What | Found by | Owner | Test |
| --- | --- | --- | --- | --- | --- | --- | --- |
| audit-4 | open | limit | plan2cad/licence.py | The licence check is off as long as the owner has not made a key pair | independent audit of 0.2.0 | claude |  |
| audit-5 | open | limit | plan2cad/cost | Only 42 rates of the official book of 2023-24 | independent audit of 0.2.0 | claude |  |
| audit-6 | open | limit | installer/build.py | The setup holds readable Python and JavaScript | independent audit of 0.2.0 | claude |  |
| pipes-1 | open | wrong result | plan2cad/site/plumbing.py | On one of 25 real plans a water pipe ends more than 5 cm from its fitting | claude | claude |  |
| pipes-2 | open | limit | plan2cad/site/plumbing.py | Minutes on the largest real plan | claude | claude |  |
| audit-1 | fixed | wrong result | plan2cad/model.py | Circles and arcs with zero or negative radius were accepted | independent audit of 0.2.0 | claude | tests/test_convert.py::test_impossible_shapes_are_refused |
| audit-2 | fixed | wrong result | plan2cad/model.py | Closed outlines with one or two corners were accepted | independent audit of 0.2.0 | claude | tests/test_convert.py::test_impossible_shapes_are_refused |
| audit-3 | fixed | wrong result | plan2cad/dxf_reader.py | The same impossible shapes came in through a DXF file. They are left out and counted now | claude | claude | tests/test_convert.py::test_damaged_shapes_in_a_file_are_left_out_and_counted |
| roads-1 | fixed | wrong result | plan2cad/site/curves.py | A negative circular length silently drops the arc, so the spirals turn too far. | road accuracy audit | codex | tests/test_audit_roads.py::test_transitions_must_fit_the_turn |
| roads-2 | fixed | crash | plan2cad/site/curves.py | Invalid plan and measured lines escape validation. | road accuracy audit | codex | tests/test_audit_roads.py::test_bad_alignment |
| roads-3 | fixed | wrong result | plan2cad/site/curves.py | Invalid fixed radii reach the curvature calculations. | road accuracy audit | codex | tests/test_audit_roads.py::test_impossible_radius |
| roads-4 | fixed | wrong result | plan2cad/site/curves.py | A bend below every listed minimum gets the lowest listed speed anyway. | road accuracy audit | codex | tests/test_audit_roads.py::test_impossible_radius |
| roads-5 | fixed | wrong result | plan2cad/site/curves.py | Adjacent outer camber runouts are added twice. | road accuracy audit | codex | tests/test_audit_roads.py::test_two_banks_do_not_add_on_the_common_straight |
| roads-6 | fixed | wrong result | plan2cad/site/curves.py | The small angle shortcut discards a supplied bend. | road accuracy audit | codex | tests/test_audit_roads.py::test_supplied_shallow_bend_keeps_its_radius |
| roads-7 | fixed | wrong result | plan2cad/site/curves.py | A requested speed between table keys is reduced even on a wide bend. | road accuracy audit | codex | tests/test_audit_roads.py::test_table_speed_between_entries_is_not_reduced_on_a_wide_curve |
| roads-8 | fixed | crash | plan2cad/site/curves.py | Speed outside the stopping distance table leaks an iterator exception. | road accuracy audit | codex | tests/test_audit_roads.py::test_invalid_speed_is_explained |
| roads-9 | fixed | crash | plan2cad/site/curves.py | Zero inside-lane radius reaches a division. | road accuracy audit | codex | tests/test_audit_roads.py::test_bad_sight_radius |
| roads-10 | fixed | crash | plan2cad/site/curves.py | Single-station profiles reach the grid solver. | road accuracy audit | codex | tests/test_audit_roads.py::test_invalid_vertical_stations |
| roads-11 | fixed | misleading text | plan2cad/site/curves.py | A flat short approach is described as too steep. | road accuracy audit | codex | tests/test_audit_roads.py::test_short_flat_road_is_not_too_steep |
| roads-12 | fixed | wrong result | plan2cad/site/curves.py | Self-intersections make measured chainage ambiguous. | road accuracy audit | codex | tests/test_audit_roads.py::test_closed_or_crossing_alignment_is_explained |
| roads-13 | fixed | limit | plan2cad/site/highway.py | Headerless eastings 1 and 2 are mistaken for point IDs. | road accuracy audit | codex | tests/test_audit_roads.py::test_two_coordinate_columns_are_never_point_numbers |
| roads-14 | fixed | wrong result | plan2cad/site/highway.py | Bad coordinates or radii are silently omitted or replaced. | road accuracy audit | codex | tests/test_audit_roads.py::test_bad_corner_is_not_dropped_or_designed_automatically |
| roads-15 | fixed | wrong result | plan2cad/site/highway.py | Decimal commas can multiply coordinates by ten or be mistaken for separators. | road accuracy audit | codex | tests/test_audit_roads.py::test_decimal_comma |
| roads-16 | fixed | wrong result | plan2cad/site/highway.py | Station sampling omits zero and rounds away part of the last interval. | road accuracy audit | codex | tests/test_audit_roads.py::test_stations_cover_whole_length |
| roads-17 | fixed | wrong result | plan2cad/site/highway.py | A clipped slope end was marked as measured ground. | road accuracy audit | codex | tests/test_audit_roads.py::test_toe_beyond_sample_window_is_not_an_intersection |
| roads-18 | fixed | wrong result | plan2cad/site/highway.py | Plan colouring uses centreline height for both slopes. | road accuracy audit | codex | tests/test_audit_roads.py::test_hillside_cut_and_fill |
| roads-19 | fixed | wrong result | plan2cad/site/highway.py | Cross-section shading uses the finished surface and loses mixed cut and fill. | road accuracy audit | codex | tests/test_audit_roads.py::test_hillside_section_shading |
| roads-20 | fixed | wrong result | plan2cad/site/highway.py | Descending stations give negative earthwork. | road accuracy audit | codex | tests/test_audit_roads.py::test_reversed_stations_are_not_negative_volume |
| roads-21 | fixed | wrong result | plan2cad/site/highway.py | Width averaging extends widening onto straights without transitions. | road accuracy audit | codex | tests/test_audit_roads.py::test_paved_area_is_independent_of_section_interval |
| roads-22 | fixed | misleading text | plan2cad/site/highway.py | Tangent grades and curve lengths are presented as proof of drainage and unobstructed visibility. | road accuracy audit | codex | tests/test_audit_roads.py::test_no_unqualified_safety_or_drainage_claim |
| roads-23 | fixed | crash | plan2cad/site/highway.py | Invalid design options bypass the form when called directly. | road accuracy audit | codex | tests/test_audit_roads.py::test_highway_rejects_bad_options |
| roads-24 | fixed | wrong result | plan2cad/site/highway.py | Invalid road dimensions and speed can yield a design. | road accuracy audit | codex | tests/test_audit_roads.py::test_highway_rejects_bad_options |
| roads-25 | fixed | wrong result | plan2cad/site/street.py | Invalid widths or street choices produce unusable parts or raw errors. | road accuracy audit | codex | tests/test_audit_roads.py::test_invalid_street_width |
| roads-26 | fixed | wrong result | plan2cad/site/street.py | The last lane dash runs outside the plan. | road accuracy audit | codex | tests/test_audit_roads.py::test_paint_stays_in_street_plan |
| roads-27 | fixed | crash | plan2cad/roads/design.py | Degenerate axes reach indexing, GEOS and division. | road accuracy audit | codex | tests/test_audit_roads.py::test_invalid_axis |
| roads-28 | fixed | crash | plan2cad/roads/design.py | An origin vertex is duplicated and breaks backward extension. | road accuracy audit | codex | tests/test_audit_roads.py::test_axis_extends_through_junction |
| roads-29 | fixed | wrong result | plan2cad/roads/design.py | A short list of arm changes silently removes roads. | road accuracy audit | codex | tests/test_audit_roads.py::test_changes_cannot_silently_drop_an_arm |
| roads-30 | fixed | wrong result | plan2cad/roads/design.py | An unclosed triangle is skipped in building conflicts. | road accuracy audit | codex | tests/test_audit_roads.py::test_triangular_building_and_boundary_touch |
| roads-31 | fixed | wrong result | plan2cad/roads/design.py | Added lane line extends beyond the drawn arm. | road accuracy audit | codex | tests/test_audit_roads.py::test_added_lane_ends_at_drawing_limit |
| roads-32 | fixed | wrong result | plan2cad/roads/design.py | An unused lane defaults to straight when only a right turn exists. | road accuracy audit | codex | tests/test_audit_roads.py::test_no_straight_arrows_when_only_exit_is_right |
| roads-33 | fixed | wrong result | plan2cad/roads/sections.py | Prefix levels ignore the stated unit, and the numeric pattern can truncate digits. | road accuracy audit | codex | tests/test_audit_roads.py::test_level_units_and_signs |
| roads-34 | fixed | limit | plan2cad/roads/sections.py | Signed decimal-comma and feet-inch level labels are missed. | road accuracy audit | codex | tests/test_audit_roads.py::test_level_units_and_signs |
| roads-35 | fixed | wrong result | plan2cad/roads/sections.py | Stripping commas and a four-digit limit distort or lose written widths. | road accuracy audit | codex | tests/test_audit_roads.py::test_width_units |
| roads-36 | fixed | wrong result | plan2cad/roads/sections.py | The slope pattern reads just the final digit. | road accuracy audit | codex | tests/test_audit_roads.py::test_slope_keeps_all_digits |
| roads-37 | fixed | wrong result | plan2cad/roads/sections.py | The fitted intercept is combined with a different scale at the drawing origin. | road accuracy audit | codex | tests/test_audit_roads.py::test_level_datum_independent_of_sheet_origin |
| roads-38 | fixed | wrong result | plan2cad/roads/sections.py | Width correction collapses ground beyond the dimensioned strips. | road accuracy audit | codex | tests/test_audit_roads.py::test_section_extension_beyond_written_strips |
| roads-39 | fixed | crash | plan2cad/roads/sections.py | A printed zero scale divides by zero. | road accuracy audit | codex | tests/test_audit_roads.py::test_zero_scale |
| roads-40 | fixed | crash | plan2cad/roads/sections.py | A water interval with equal endpoints reaches an invalid clipping rectangle. | road accuracy audit | codex | tests/test_audit_roads.py::test_zero_width_standing_water |
| roads-41 | fixed | wrong result | plan2cad/roads/sections_out.py | Sorting a reversed profile changes the order of the two kerb heights. | road accuracy audit | codex | tests/test_audit_roads.py::test_reversing_ground_does_not_move_kerb_to_other_strip |
| roads-42 | fixed | wrong result | plan2cad/roads/sections_out.py | Water area is rounded before the spreadsheet multiplies by length. | road accuracy audit | codex | tests/test_audit_roads.py::test_water_area_and_volume_use_unrounded_geometry |
| roads-43 | fixed | wrong result | plan2cad/roads/sections_out.py | An empty water intersection gives NaN depth and positive width. | road accuracy audit | codex | tests/test_audit_roads.py::test_dry_section_is_finite |
| roads-44 | fixed | wrong result | plan2cad/roads/sections_out.py | The displayed width discrepancy compares corrected dimensions to themselves. | road accuracy audit | codex | tests/test_audit_roads.py::test_no_unearned_precision_in_strip_agreement |
| roads-45 | fixed | wrong result | plan2cad/roads/job.py | Lane length counts gaps and ignores which dashes were actually drawn. | road accuracy audit | codex | tests/test_audit_roads.py::test_lane_summary_measures_paint |
| roads-46 | fixed | wrong result | plan2cad/roads/job.py | Jobs on one cached drawing overwrite each other's old marking layer choices. | road accuracy audit | codex | tests/test_audit_roads.py::test_cached_jobs_have_separate_old_layers |
| roads-47 | fixed | wrong result | plan2cad/roads/job.py | A hidden DXF block contributes visible kerbs. | road accuracy audit | codex | tests/test_audit_roads.py::test_hidden_block_is_not_a_kerb |
| roads-48 | fixed | wrong result | plan2cad/roads/job.py | A longer ratio is mistaken for a 1:n plot scale. | road accuracy audit | codex | tests/test_audit_roads.py::test_drawing_scale_is_not_the_tail_of_a_ratio |
| roads-49 | fixed | wrong result | plan2cad/roads/job.py | Modulo discards a full revolution in an ARC entity. | road accuracy audit | codex | tests/test_audit_roads.py::test_full_circle_arc_keeps_circumference |
| roads-50 | fixed | wrong result | plan2cad/roads/job.py | A tie between PDF plot scales is silently resolved as certain. | road accuracy audit | codex | tests/test_audit_roads.py::test_conflicting_pdf_scales_need_a_choice |
| roads-51 | fixed | wrong result | plan2cad/roads/lanes.py | Axis-aligned closing lines add triangles at the ends of a diagonal road. | road accuracy audit | codex | tests/test_audit_roads.py::test_diagonal_kerbs_close_perpendicular_to_road |
| roads-52 | fixed | crash | plan2cad/roads/lanes.py | Bad arrow spacing reaches division and rounding or is silently accepted. | road accuracy audit | codex | tests/test_audit_roads.py::test_invalid_arrow_interval |
| roads-53 | fixed | wrong result | plan2cad/roads/lanes.py | An empty search on an explicit crossing layer falls back to unrelated lines. | road accuracy audit | codex | tests/test_audit_roads.py::test_explicit_crossing_layer_prevents_guesses |
| roads-54 | fixed | wrong result | plan2cad/roads/lanes.py | The order of crossing strips decides a compulsory turn at a two-way T. | road accuracy audit | codex | tests/test_audit_roads.py::test_dead_end_does_not_pick_first_of_two_directions |
| roads-55 | fixed | wrong result | plan2cad/marking.py | Averaging directions on opposite sides of the 45 degree wrap destroys the plan angle. | road accuracy audit | codex | tests/test_audit_roads.py::test_angle_mean_wraps_at_diagonal |
| roads-56 | fixed | wrong result | plan2cad/marking.py | A freestanding wall is counted as floor area. | road accuracy audit | codex | tests/test_audit_roads.py::test_free_standing_wall_is_not_floor |
| roads-57 | fixed | wrong result | plan2cad/marking.py | Tag matching uses the first letter of multi-letter prefixes. | road accuracy audit | codex | tests/test_audit_roads.py::test_tag_type_uses_whole_prefix |
| roads-58 | fixed | wrong result | plan2cad/marking.py | A shared mark merges different opening types into the majority type. | road accuracy audit | codex | tests/test_audit_roads.py::test_conflicting_tags_do_not_merge_door_and_window |
| roads-59 | fixed | wrong result | plan2cad/boq.py | Raised ramp paint geometry is omitted from the bill. | road accuracy audit | claude | tests/test_audit_roads.py::test_paint_on_the_ramps_is_in_the_quantities |
| roads-62 | fixed | wrong result | plan2cad/roads/design.py | Zero-width buffering drops part of a crossed building outline. | road accuracy audit | codex | tests/test_audit_roads.py::test_crossed_outline_keeps_both_lobes |
| roads-63 | fixed | crash | plan2cad/site/curves.py | Automatic sizing divides by a rounded zero for a tiny supplied turn. | road accuracy audit | codex | tests/test_audit_roads.py::test_tiny_fixed_turn_does_not_lose_precision |
| roads-64 | fixed | limit | plan2cad/site/street.py | Extreme width bypasses the supported street range. | road accuracy audit | codex | tests/test_audit_roads.py::test_extreme_street_width |
| roads-65 | fixed | crash | plan2cad/site/highway.py | Extreme dimensions reach NumPy allocation before rejection. | road accuracy audit | codex | tests/test_audit_roads.py::test_extreme_highway_width |
| edit-1 | fixed | wrong result | plan2cad/edit/elements.py | A door or window beside a corner stood in no wall: it could not be resized or moved, and did not go along with its wall (52 of 216 openings on three real plans) | own check on real plans | claude | tests/test_edit.py::test_a_door_in_a_corner_stands_in_the_wall_that_runs_on |
| edit-2 | fixed | wrong result | plan2cad/cad_export.py | A door that was found twice on one place was counted twice | own check on real plans | claude | tests/test_marks.py::test_a_door_that_was_found_twice_is_one_door |
| accidents-1 | fixed | limit | plan2cad/roads/accidents.py | Dates such as 09.01.2023 were refused | own check on real plans | claude | tests/test_studies.py::test_accidents_page |
