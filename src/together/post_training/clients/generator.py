from __future__ import annotations

import math
from uuid import uuid4
from typing import Any, Mapping, Iterable, cast
from dataclasses import dataclass

from .._loop import LoopGate, on_client_loop
from .session import SessionClient
from ..._types import omit
from .._arrays import coerce_model_input
from .._payloads import prepare_operation_body, resolve_result_payload
from .._operations import DEFAULT_OPERATION_TIMEOUT, DEFAULT_OPERATION_INTERVAL
from ...types.post_training.sample_result import SampleResult
from ...types.post_training.sampling_params import SamplingParams
from ...types.post_training.sample_operation import Output as SampleBatchResult, SampleOperation
from ...types.post_training.model_input_param import ModelInput
from ...types.post_training.operation_sample_params import OperationSampleParams


def _validate_capture_params(params: Mapping[str, object]) -> None:
    """Reject greedy or truncated distributions before submitting a stability capture."""
    temperature = params.get("temperature", 1.0)
    if isinstance(temperature, bool) or not isinstance(temperature, (int, float)) or not 1e-6 < temperature < math.inf:
        raise ValueError("capture_stability_info requires a finite temperature greater than 1e-6.")
    if params.get("top_p", 1) != 1 or params.get("top_k", -1) != -1:
        raise ValueError(
            "capture_stability_info requires untruncated sampling. Leave top_p unset or 1 and top_k unset or -1."
        )


async def _submit_sample_batch(
    session: SessionClient,
    *,
    model_inputs: list[ModelInput],
    num_samples: int | None = None,
    sampling_params: SamplingParams | None = None,
    prompt_logprobs: bool | None = None,
    topk_prompt_logprobs: int | None = None,
    return_routed_experts: bool | None = None,
    capture_stability_info: bool | None = None,
) -> SampleOperation:
    """POST a sample operation without waiting for it."""
    if capture_stability_info and sampling_params is not None:
        _validate_capture_params(sampling_params)
    body: dict[str, Any] = {
        "model_inputs": [
            coerce_model_input(model_input, f"prompts[{index}]") for index, model_input in enumerate(model_inputs)
        ]
    }
    if sampling_params is not None:
        body["sampling_params"] = sampling_params
    if num_samples is not None:
        body["num_samples"] = num_samples
    if prompt_logprobs is not None:
        body["prompt_logprobs"] = prompt_logprobs
    if topk_prompt_logprobs is not None:
        body["topk_prompt_logprobs"] = topk_prompt_logprobs
    if return_routed_experts is not None:
        body["return_routed_experts"] = return_routed_experts
    if capture_stability_info is not None:
        body["capture_stability_info"] = capture_stability_info

    body, large_payload_id = await prepare_operation_body(
        session._client,
        session_id=session._session_id,
        body=body,
        expected_type=OperationSampleParams,
    )
    extra_body = {"payload_id": large_payload_id} if large_payload_id is not None else None
    return await session._client.post_training.operations.sample(
        session._session_id,
        idempotency_key=str(uuid4()),
        model_inputs=cast("list[ModelInput]", body["model_inputs"]),
        num_samples=body.get("num_samples", omit),
        sampling_params=body.get("sampling_params", omit),
        prompt_logprobs=body.get("prompt_logprobs", omit),
        topk_prompt_logprobs=body.get("topk_prompt_logprobs", omit),
        return_routed_experts=body.get("return_routed_experts", omit),
        capture_stability_info=body.get("capture_stability_info", omit),
        extra_body=extra_body,
    )


def _prompt_logprobs_from_results(results: Iterable[SampleResult]) -> list[list[float]]:
    logprobs: list[list[float]] = []
    for index, result in enumerate(results):
        if result.prompt_logprobs is None:
            msg = (
                f"Sample result for prompt {index} did not include prompt logprobs; the generator may not support them"
            )
            raise RuntimeError(msg)
        logprobs.append(result.prompt_logprobs)
    return logprobs


@dataclass(frozen=True)
class Generator:
    """Sample from a training session.

    Set ``capture_stability_info=True`` on a sampling call to use Score Centering.
    On supported models with a trainer, each sequence returns a ``capture_key``
    for its ``StabilityInfoSegment`` and logprobs at the sampling temperature.
    Pass these logprobs unchanged to the trainer. Use the same temperature
    for every sequence in a training request, for example ``temperature=0.7``.
    Leave ``top_p`` and ``top_k`` unset or use ``top_p=1`` and ``top_k=-1``.
    """

    _session: SessionClient

    @property
    def session_id(self) -> str:
        return self._session.session_id

    @property
    def _loop(self) -> LoopGate:
        return self._session._loop

    def sample(
        self,
        prompt: ModelInput,
        num_samples: int | None = None,
        sampling_params: SamplingParams | None = None,
        *,
        prompt_logprobs: bool | None = None,
        topk_prompt_logprobs: int | None = None,
        return_routed_experts: bool | None = None,
        capture_stability_info: bool | None = None,
        timeout: float | None = DEFAULT_OPERATION_TIMEOUT,
        interval: float = DEFAULT_OPERATION_INTERVAL,
    ) -> SampleResult:
        return self._session.run(
            self.sample_async(
                prompt,
                num_samples=num_samples,
                sampling_params=sampling_params,
                prompt_logprobs=prompt_logprobs,
                topk_prompt_logprobs=topk_prompt_logprobs,
                return_routed_experts=return_routed_experts,
                capture_stability_info=capture_stability_info,
                timeout=timeout,
                interval=interval,
            )
        )

    @on_client_loop
    async def sample_async(
        self,
        prompt: ModelInput,
        num_samples: int | None = None,
        sampling_params: SamplingParams | None = None,
        *,
        prompt_logprobs: bool | None = None,
        topk_prompt_logprobs: int | None = None,
        return_routed_experts: bool | None = None,
        capture_stability_info: bool | None = None,
        timeout: float | None = DEFAULT_OPERATION_TIMEOUT,
        interval: float = DEFAULT_OPERATION_INTERVAL,
    ) -> SampleResult:
        results = await self.sample_batch_async(
            [prompt],
            num_samples=num_samples,
            sampling_params=sampling_params,
            prompt_logprobs=prompt_logprobs,
            topk_prompt_logprobs=topk_prompt_logprobs,
            return_routed_experts=return_routed_experts,
            capture_stability_info=capture_stability_info,
            timeout=timeout,
            interval=interval,
        )
        return results[0]

    def sample_batch(
        self,
        prompts: Iterable[ModelInput],
        num_samples: int | None = None,
        sampling_params: SamplingParams | None = None,
        *,
        prompt_logprobs: bool | None = None,
        topk_prompt_logprobs: int | None = None,
        return_routed_experts: bool | None = None,
        capture_stability_info: bool | None = None,
        timeout: float | None = DEFAULT_OPERATION_TIMEOUT,
        interval: float = DEFAULT_OPERATION_INTERVAL,
    ) -> list[SampleResult]:
        return self._session.run(
            self.sample_batch_async(
                prompts,
                num_samples=num_samples,
                sampling_params=sampling_params,
                prompt_logprobs=prompt_logprobs,
                topk_prompt_logprobs=topk_prompt_logprobs,
                return_routed_experts=return_routed_experts,
                capture_stability_info=capture_stability_info,
                timeout=timeout,
                interval=interval,
            )
        )

    @on_client_loop
    async def sample_batch_async(
        self,
        prompts: Iterable[ModelInput],
        num_samples: int | None = None,
        sampling_params: SamplingParams | None = None,
        *,
        prompt_logprobs: bool | None = None,
        topk_prompt_logprobs: int | None = None,
        return_routed_experts: bool | None = None,
        capture_stability_info: bool | None = None,
        timeout: float | None = DEFAULT_OPERATION_TIMEOUT,
        interval: float = DEFAULT_OPERATION_INTERVAL,
    ) -> list[SampleResult]:
        operation = await _submit_sample_batch(
            self._session,
            model_inputs=list(prompts),
            num_samples=num_samples,
            sampling_params=sampling_params,
            prompt_logprobs=prompt_logprobs,
            topk_prompt_logprobs=topk_prompt_logprobs,
            return_routed_experts=return_routed_experts,
            capture_stability_info=capture_stability_info,
        )
        result = await self._session._submit_and_wait(
            operation,
            timeout=timeout,
            interval=interval,
        )
        resolved = await resolve_result_payload(
            self._session._client,
            session_id=self._session._session_id,
            result=cast(SampleBatchResult, result),
        )
        return resolved.results

    def compute_logprobs(
        self,
        prompt: ModelInput,
        *,
        timeout: float | None = DEFAULT_OPERATION_TIMEOUT,
        interval: float = DEFAULT_OPERATION_INTERVAL,
    ) -> list[float]:
        return self._session.run(self.compute_logprobs_async(prompt, timeout=timeout, interval=interval))

    @on_client_loop
    async def compute_logprobs_async(
        self,
        prompt: ModelInput,
        *,
        timeout: float | None = DEFAULT_OPERATION_TIMEOUT,
        interval: float = DEFAULT_OPERATION_INTERVAL,
    ) -> list[float]:
        logprobs = await self.compute_logprobs_batch_async(
            [prompt],
            timeout=timeout,
            interval=interval,
        )
        return logprobs[0]

    def compute_logprobs_batch(
        self,
        prompts: Iterable[ModelInput],
        *,
        timeout: float | None = DEFAULT_OPERATION_TIMEOUT,
        interval: float = DEFAULT_OPERATION_INTERVAL,
    ) -> list[list[float]]:
        return self._session.run(self.compute_logprobs_batch_async(prompts, timeout=timeout, interval=interval))

    @on_client_loop
    async def compute_logprobs_batch_async(
        self,
        prompts: Iterable[ModelInput],
        *,
        timeout: float | None = DEFAULT_OPERATION_TIMEOUT,
        interval: float = DEFAULT_OPERATION_INTERVAL,
    ) -> list[list[float]]:
        results = await self.sample_batch_async(
            prompts,
            num_samples=1,
            sampling_params=SamplingParams(max_tokens=1),
            prompt_logprobs=True,
            timeout=timeout,
            interval=interval,
        )
        return _prompt_logprobs_from_results(results)
