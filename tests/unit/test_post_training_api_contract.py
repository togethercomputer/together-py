from __future__ import annotations

import json
import asyncio
import inspect
from typing import Any, Optional, get_args, get_origin, get_type_hints
from dataclasses import field, dataclass
from typing_extensions import Required

import httpx
import pytest

from together import AsyncTogether
from together._compat import get_model_fields, field_is_required
from together.post_training import (
    Sample,
    Gradient,
    LossConfig,
    ModelInput,
    SessionClient,
    StabilityInfoSegment,
    ScoreCenteringLossParams,
    _payloads,
)
from together.types.post_training import (
    operation_sample_params,
    operation_forward_backward_params,
    operation_custom_forward_backward_params,
)
from together.post_training.clients.generator import Generator
from together.resources.post_training.operations import OperationsResource, AsyncOperationsResource
from together.types.post_training.sampled_sequence import SampledSequence

_ROUTING_KEY = "routing/session/0123456789abcdef0123456789abcdef.22"
_CAPTURE_KEY = "capture/session/0123456789abcdef0123456789abcdef.topk-2-32-3f333333"
_COMBINED_KEY = "capture/session/0123456789abcdef0123456789abcdef.routing-22.topk-2-32-3f333333"


def test_capture_key_contract() -> None:
    for shape in (Sample, operation_forward_backward_params.Sample, operation_custom_forward_backward_params.Sample):
        hints = get_type_hints(shape, include_extras=True)
        assert set(hints) == {"model_input", "loss_fn_inputs", "routed_experts_key", "stability_info_segments"}
        assert get_args(hints["stability_info_segments"]) == (StabilityInfoSegment,)
        assert hints["routed_experts_key"] is str
        assert {name for name, hint in hints.items() if get_origin(hint) is Required} == {
            "model_input",
            "loss_fn_inputs",
        }
    sequence_fields = get_model_fields(SampledSequence)
    assert "routed_experts" not in sequence_fields
    for key in ("routed_experts_key", "capture_key"):
        assert sequence_fields[key].annotation == Optional[str]
        assert not field_is_required(sequence_fields[key])


def test_sampling_parameters() -> None:
    sampling_fields = {
        "model_inputs",
        "sampling_params",
        "num_samples",
        "prompt_logprobs",
        "topk_prompt_logprobs",
        "return_routed_experts",
        "capture_stability_info",
    }
    assert set(get_type_hints(operation_sample_params.OperationSampleParams)) - {"idempotency_key"} == sampling_fields
    for resource in (OperationsResource, AsyncOperationsResource):
        parameters = inspect.signature(resource.sample).parameters
        assert sampling_fields <= parameters.keys()
        assert "return_routed_experts_object_uri" not in parameters
    for method in (Generator.sample, Generator.sample_async, Generator.sample_batch, Generator.sample_batch_async):
        parameters = inspect.signature(method).parameters
        assert "topk_prompt_logprobs" in parameters
        assert "return_routed_experts" in parameters
        assert parameters["capture_stability_info"].default is None
        assert "return_routed_experts_object_uri" not in parameters


@dataclass
class _RLTransport:
    requests: list[httpx.Request] = field(default_factory=list[httpx.Request])
    uploads: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.host == "payload.example":
            self.uploads.append(json.loads(request.content))
            assert "Authorization" not in request.headers
            assert "Idempotency-Key" not in request.headers
            return httpx.Response(200)
        if request.url.path.endswith("/payloads/upload-url"):
            assert "Idempotency-Key" not in request.headers
            return httpx.Response(200, json={"payload_id": "payload-1", "upload_url": "https://payload.example/body"})
        operation = request.url.path.split("/operations/")[1].split("/")[0]
        output: dict[str, Any]
        if operation == "sample":
            body = json.loads(request.content)
            key = _ROUTING_KEY
            if body.get("capture_stability_info"):
                key = _COMBINED_KEY if body.get("return_routed_experts") else _CAPTURE_KEY
            output = {
                "results": [
                    {
                        "sequences": [
                            {
                                "tokens": [20, 21],
                                "stop_reason": "STOP_REASON_LENGTH",
                                "prompt_cache_hit_tokens": 0,
                                "logprobs": [-0.2, -0.3],
                                "capture_key": key,
                                "routed_experts_key": key if body.get("return_routed_experts") else None,
                            }
                        ]
                    }
                ],
            }
        elif operation == "forward-backward":
            output = {"loss": 0.0}
        else:
            assert operation == "custom-forward-backward"
            output = {}
        return httpx.Response(
            200, json={"id": "op-1", "status": "TRAINING_OPERATION_STATUS_COMPLETED", "output": output}
        )


async def _sample_sequence(
    generator: Generator, prompt: ModelInput, *, async_mode: bool, batch: bool, **kwargs: Any
) -> SampledSequence:
    method = "sample_batch" if batch else "sample"
    if async_mode:
        result = await getattr(generator, method + "_async")([prompt] if batch else prompt, **kwargs)
    else:
        result = await asyncio.to_thread(getattr(generator, method), [prompt] if batch else prompt, **kwargs)
    return (result[0] if batch else result).sequences[0]


@pytest.mark.parametrize("async_mode", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize("batch", [False, True], ids=["single", "batch"])
@pytest.mark.parametrize("large", [False, True], ids=["inline", "r2"])
@pytest.mark.parametrize("custom", [False, True], ids=["loss", "custom-gradient"])
async def test_routing_key_round_trip(
    monkeypatch: pytest.MonkeyPatch, async_mode: bool, batch: bool, large: bool, custom: bool
) -> None:
    transport = _RLTransport()
    client = AsyncTogether(api_key="test-key", http_client=httpx.AsyncClient(transport=httpx.MockTransport(transport)))
    session = SessionClient("session", "res", _client=client)
    prompt = ModelInput(chunks=[{"encoded_text": {"tokens": list(range(20))}}])
    try:
        sequence = await _sample_sequence(
            session.generator,
            prompt,
            async_mode=async_mode,
            batch=batch,
            return_routed_experts=True,
            topk_prompt_logprobs=5,
        )
        assert sequence.routed_experts_key == _ROUTING_KEY
        assert sequence.capture_key == sequence.routed_experts_key
        tokens = list(range(20)) + [int(token) for token in sequence.tokens]
        sample = Sample(
            model_input={"chunks": [{"encoded_text": {"tokens": tokens[:-1]}}]},
            loss_fn_inputs={
                "target_tokens": {"data": tokens[1:], "dtype": "int64"},
                "weights": {"data": [1.0] * (len(tokens) - 1), "dtype": "float32"},
            },
            routed_experts_key=sequence.routed_experts_key,
        )
        if large:
            monkeypatch.setattr(_payloads, "_LARGE_PAYLOAD_THRESHOLD", 1)
        training_kwargs: dict[str, Any] = {"samples": [sample]}
        if custom:
            training_kwargs["gradients"] = [Gradient(data=[0.1] * (len(tokens) - 1), dtype="D_TYPE_FLOAT32")]
        else:
            training_kwargs["loss"] = LossConfig(type="LOSS_TYPE_CROSS_ENTROPY")
        method = "custom_forward_backward" if custom else "forward_backward"
        if async_mode:
            await getattr(session.trainer, method + "_async")(**training_kwargs)
        else:
            await asyncio.to_thread(getattr(session.trainer, method), **training_kwargs)
    finally:
        await session.detach_async()

    posts = [
        request for request in transport.requests if request.method == "POST" and "/operations/" in request.url.path
    ]
    assert len(posts) == 2
    assert all(request.headers.get("Idempotency-Key") for request in posts)
    sample_body = json.loads(posts[0].content)
    assert "capture_stability_info" not in sample_body
    assert sample_body["return_routed_experts"] is True
    assert sample_body["topk_prompt_logprobs"] == 5
    assert "return_routed_experts_object_uri" not in sample_body
    body = json.loads(posts[1].content)
    assert body["samples"][0]["routed_experts_key"] == _ROUTING_KEY
    assert "routed_experts" not in body["samples"][0]
    if large:
        assert body["payload_id"] == "payload-1"
        assert len(body["samples"][0]["loss_fn_inputs"]["target_tokens"]["data"]) == 8
        assert transport.uploads[0]["samples"] == [sample]
    else:
        assert "payload_id" not in body
        assert not transport.uploads
        assert body["samples"] == [sample]


@pytest.mark.parametrize("async_mode", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize("batch", [False, True], ids=["single", "batch"])
@pytest.mark.parametrize("large", [False, True], ids=["inline", "r2"])
@pytest.mark.parametrize("routing", [False, True], ids=["stability", "stability-and-routing"])
async def test_score_centering_round_trip(
    monkeypatch: pytest.MonkeyPatch, async_mode: bool, batch: bool, large: bool, routing: bool
) -> None:
    if large:
        monkeypatch.setattr(_payloads, "_LARGE_PAYLOAD_THRESHOLD", 1)
    transport = _RLTransport()
    client = AsyncTogether(api_key="test-key", http_client=httpx.AsyncClient(transport=httpx.MockTransport(transport)))
    session = SessionClient("session", "res", _client=client)
    prompt = ModelInput(chunks=[{"encoded_text": {"tokens": list(range(20))}}])
    loss = LossConfig(
        type="LOSS_TYPE_SCORE_CENTERING",
        score_centering_params=ScoreCenteringLossParams(
            importance_weighting="SCORE_CENTERING_IMPORTANCE_WEIGHTING_TIS", tis_clip=2.0, kl_coeff=0.03
        ),
    )
    try:
        sequence = await _sample_sequence(
            session.generator,
            prompt,
            async_mode=async_mode,
            batch=batch,
            capture_stability_info=True,
            return_routed_experts=routing,
            sampling_params={"temperature": 0.7, "top_p": 1.0, "top_k": -1},
        )
        assert sequence.capture_key is not None
        assert sequence.capture_key == (_COMBINED_KEY if routing else _CAPTURE_KEY)
        assert sequence.routed_experts_key == (sequence.capture_key if routing else None)
        assert sequence.logprobs is not None
        assert sequence.logprobs == [-0.2, -0.3]
        segment = StabilityInfoSegment(key=sequence.capture_key, offset=19, length=2)
        sample = Sample(
            model_input={"chunks": [{"encoded_text": {"tokens": list(range(21))}}]},
            loss_fn_inputs={
                "target_tokens": {"data": list(range(1, 20)) + [int(t) for t in sequence.tokens], "dtype": "int64"},
                "weights": {"data": [0.0] * 19 + [1.0, 1.0], "dtype": "float32"},
                "advantages": {"data": [0.0] * 19 + [0.5, 0.5], "dtype": "float32"},
                "logprobs": {"data": [0.0] * 19 + sequence.logprobs, "dtype": "float32"},
            },
            stability_info_segments=iter([segment]),
        )
        if sequence.routed_experts_key is not None:
            sample["routed_experts_key"] = sequence.routed_experts_key
        if async_mode:
            await session.trainer.forward_backward_async(samples=[sample], loss=loss)
        else:
            await asyncio.to_thread(session.trainer.forward_backward, samples=[sample], loss=loss)
    finally:
        await session.detach_async()

    sample_post, train_post = [
        json.loads(request.content) for request in transport.requests if "/operations/" in request.url.path
    ]
    assert sample_post["capture_stability_info"] is True
    assert sample_post["sampling_params"] == {"temperature": 0.7, "top_p": 1.0, "top_k": -1}
    assert train_post["samples"][0]["stability_info_segments"] == [segment]
    if large:
        assert sample_post["payload_id"] == train_post["payload_id"] == "payload-1"
        sample_post, train_post = transport.uploads
    assert sample_post["capture_stability_info"] is True
    assert sample_post["sampling_params"]["temperature"] == 0.7
    assert sample_post["model_inputs"] == [prompt]
    assert train_post["loss"] == loss
    assert train_post["samples"] == [{**sample, "stability_info_segments": [segment]}]
