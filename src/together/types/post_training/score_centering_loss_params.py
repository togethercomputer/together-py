# File generated from our OpenAPI spec by Stainless. See CONTRIBUTING.md for details.

from __future__ import annotations

from typing_extensions import TypedDict

from .score_centering_kl_estimator import ScoreCenteringKlEstimator
from .score_centering_importance_weighting import ScoreCenteringImportanceWeighting

__all__ = ["ScoreCenteringLossParams"]


class ScoreCenteringLossParams(TypedDict, total=False):
    """
    Configures Score Centering to reduce drift when the sampling and training policies differ. Set `capture_stability_info` when sampling, then pass each sequence's `capture_key` in a `stability_info_segments` entry when training. All parameters are optional.
    """

    importance_weighting: ScoreCenteringImportanceWeighting
    """
    Detached weight on each trained token's score, from the importance ratio r
    between the trained policy's and the sampler's probability of the sampled token.
    SCORE_CENTERING_IMPORTANCE_WEIGHTING_NONE applies no weight.
    SCORE_CENTERING_IMPORTANCE_WEIGHTING_TIS truncates the ratio at tis_clip, min(r,
    tis_clip). SCORE_CENTERING_IMPORTANCE_WEIGHTING_MIS keeps the ratio inside
    [mis_low, mis_high] and gives a token outside that band weight 0. Defaults to
    SCORE_CENTERING_IMPORTANCE_WEIGHTING_NONE.
    """

    kl_coeff: float
    """
    Coefficient on a per-token penalty on the KL divergence from the sampler to the
    trained policy at the sampled token, estimated with kl_estimator and added at
    every trained token whatever its advantage. 0 disables the penalty. Must
    be >= 0. Defaults to 0.
    """

    kl_estimator: ScoreCenteringKlEstimator
    """
    Per-token estimator of the KL divergence kl_coeff penalizes, with r the
    importance ratio at the sampled token: SCORE_CENTERING_KL_ESTIMATOR_K3 is r -
    log r - 1, SCORE_CENTERING_KL_ESTIMATOR_K1 is -log r. Defaults to
    SCORE_CENTERING_KL_ESTIMATOR_K3.
    """

    mis_high: float
    """
    Highest importance ratio SCORE_CENTERING_IMPORTANCE_WEIGHTING_MIS keeps, and
    only valid with it. Must be above mis_low. Defaults to 5.0.
    """

    mis_low: float
    """
    Lowest importance ratio SCORE_CENTERING_IMPORTANCE_WEIGHTING_MIS keeps, and only
    valid with it. Must be >= 0 and below mis_high. Defaults to 0.5.
    """

    tis_clip: float
    """
    Upper bound on the importance ratio under
    SCORE_CENTERING_IMPORTANCE_WEIGHTING_TIS, and only valid with it. Must be
    greater than 0. Defaults to 2.0.
    """
