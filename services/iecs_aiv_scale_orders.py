"""Repeatable Waisi stock replay for the 96-endpoint AIV exercise."""

from iecs_edge_order_plan import default_manifest


WAVE_SIZE = 50
WAVE_COUNT = 20
TOTAL_ORDERS = WAVE_COUNT * WAVE_SIZE

# Extra transfer work selected from the Waisi survey. Each pair contains a
# top-tier 20 ft pick and a distinct, unoccupied ground slot. Scene preparation
# checks the stock, crane travel and access road again before issuing commands.
_TRANSFERS = (
    (2, '1B4732', 21, '274741'),
    (3, '1A4713', 22, '264721'),
    (4, '1E5112', 23, '2J4911'),
    (5, '1F4712', 24, '2K4711'),
    (6, '1G4732', 25, '254721'),
    (7, '184711', 26, '2L4711'),
    (8, '174712', 27, '224741'),
    (9, '1J4712', 28, '214911'),
    (10, '164722', 29, '204751'),
    (11, '154742', 30, '3D4741'),
    (13, '134722', 5, '1F4751'),
    (16, '2A4731', 7, '184761'),
    (19, '2G4343', 8, '174731'),
    (20, '2H4712', 12, '1L4911'),
    (21, '275113', 15, '2D4521'),
    (22, '264712', 16, '2A4711'),
    (24, '2K4742', 17, '2E4711'),
    (26, '2L4722', 18, '2F4911'),
    (27, '225933', 19, '2G4751'),
    (29, '204712', 20, '2H4741'),
)


def scale_manifest(wave):
    """One zero-based wave, reusing calibrated routes with fresh job and box IDs.

    The scene restores its original temporary ship and yard stock between
    waves. This is a load test, not a permanent inventory transaction.
    """
    if type(wave) is not int or not 0 <= wave < WAVE_COUNT:
        raise ValueError(f'批次序号须为 0 到 {WAVE_COUNT - 1} 的整数')
    jobs = [job for job in default_manifest() if 'vehicle' in job]
    jobs.extend(dict(flow='transfer', source=source, target=target,
                     source_rtg=f'RTG{pick:02}', target_rtg=f'RTG{place:02}')
                for pick, source, place, target in _TRANSFERS)
    if len(jobs) != WAVE_SIZE:
        raise ValueError('场内作业模板变化，请核对 50 台 AIV 的作业清单')
    for index, job in enumerate(jobs, 1):
        serial = wave * WAVE_SIZE + index
        job.update(id=f'IECS96-{serial:04}', container=f'IECS{serial:07}', vehicle=f'AIV{index:02}')
    return jobs
