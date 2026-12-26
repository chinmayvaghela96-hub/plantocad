# Issues

Made by `docs/features.py` from `docs/issues.json`.

3 fixed, 5 open.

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
