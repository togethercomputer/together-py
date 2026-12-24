"""Round-trip Tinker provenance through the same HTTP operations as native Score Centering."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

pytest.importorskip("tinker")

from tinker import types

from together import AsyncTogether
from together.post_training import SessionClient
from tests.unit._post_training_tinker import _WEIGHTS_SYNC_OUTPUT, _training_client

_PROMPT = types.ModelInput.from_ints([1, 2])
_PARAMS = types.SamplingParams(temperature=0.7, max_tokens=2)
_FIRST = {"capture_key": "opaque/first", "tokens": [10, 11], "logprobs": [-0.5, -0.25]}
_SECOND = {"capture_key": "opaque/second", "tokens": [20], "logprobs": [-0.125]}


class _Transport:
    def __init__(self, *sequences: dict[str, Any]) -> None:
        self.sequences = iter(sequences)
        self.samples: list[dict[str, Any]] = []
        self.training: list[dict[str, Any]] = []

    def session(self) -> SessionClient:
        http = httpx.AsyncClient(transport=httpx.MockTransport(self))
        client = AsyncTogether(api_key="test-key", http_client=http, max_retries=0)
        return SessionClient("session", "res", _client=client, _owns_session=False)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        operation = request.url.path.rsplit("/", 1)[-1]
        output: dict[str, Any]
        if operation == "weights-sync":
            output = _WEIGHTS_SYNC_OUTPUT
        elif operation == "sample":
            self.samples.append(body)
            sequences = [
                {"stop_reason": "STOP_REASON_STOP", "prompt_cache_hit_tokens": 0, **next(self.sequences)}
                for _ in range(body["num_samples"])
            ]
            result = {"sequences": sequences, "policy_segments": []}
            if body.get("prompt_logprobs"):
                result["prompt_logprobs"] = [0.0, -0.5]
            output = {"results": [result]}
        else:
            assert operation == "forward-backward"
            self.training.append(body)
            output = {"loss": 0.25}
            if body.get("forward_only"):
                output["loss_fn_outputs"] = [{"tensors": {"logprobs": {"data": [0.0, -0.75], "dtype": "float32"}}}]
        return httpx.Response(200, json={"id": "op", "status": "TRAINING_OPERATION_STATUS_COMPLETED", "output": output})


def test_stable_reinforce_uses_the_selected_completion_and_tinker_kl_defaults() -> None:
    transport = _Transport(_FIRST, _SECOND)
    with transport.session() as session:
        training = _training_client(session)
        sampler = training.save_weights_and_get_sampling_client(record_stability_info=True)
        first, selected = sampler.sample(_PROMPT, 2, _PARAMS).result().sequences
        assert first.sequence_id != selected.sequence_id
        assert selected.logprobs == [-0.125]
        key = selected.sequence_id
        datum = types.Datum(
            model_input=_PROMPT,
            loss_fn_inputs={
                "target_tokens": [2, *selected.tokens],
                "logprobs": [0.0, *selected.logprobs],
                "advantages": [0.0, 0.5],
            },
        ).with_provenance(
            model_input=[types.PromptProvenanceSpan(sequence_id=key, length=2)],
            loss_fn_inputs=[
                types.PromptProvenanceSpan(sequence_id=key, offset=1, length=1),
                types.SampledProvenanceSpan(sequence_id=key, length=1),
            ],
        )
        scores = training.forward([datum], "stable_reinforce").result()
        result = training.forward_backward([datum], "stable_reinforce").result()

    assert scores.loss_fn_outputs[0]["logprobs"].data == [0.0, -0.75]
    assert result.metrics["loss:sum"] == 0.25
    assert transport.samples[0]["capture_stability_info"] is True
    assert transport.samples[0]["sampling_params"]["temperature"] == 0.7
    scoring, post = transport.training
    assert scoring["forward_only"] and not post.get("forward_only")
    assert scoring["samples"] == post["samples"]
    assert scoring["loss"] == post["loss"]
    assert post["loss"] == {
        "type": "LOSS_TYPE_SCORE_CENTERING",
        "score_centering_params": {"kl_coeff": 0.01, "kl_estimator": "SCORE_CENTERING_KL_ESTIMATOR_K1"},
    }
    (sample,) = post["samples"]
    assert sample["stability_info_segments"] == [{"key": "opaque/second", "offset": 1, "length": 1}]
    assert sample["loss_fn_inputs"]["target_tokens"]["data"] == [2, 20]
    assert sample["loss_fn_inputs"]["logprobs"]["data"] == [0.0, -0.125]


async def test_stable_reinforce_async_places_multiple_captures_on_shifted_targets() -> None:
    transport = _Transport(_FIRST, _SECOND)
    async with transport.session() as session:
        training = _training_client(session)
        sampler = await training.save_weights_and_get_sampling_client_async(record_stability_info=True)
        (a,) = (await sampler.sample_async(_PROMPT, 1, _PARAMS)).sequences
        prompt = types.ModelInput.from_ints([1, 2, *a.tokens, 3])
        (b,) = (await sampler.sample_async(prompt, 1, _PARAMS)).sequences
        assert a.logprobs is not None and b.logprobs is not None
        first = types.SampledProvenanceSpan(sequence_id=a.sequence_id, length=2)
        tool = types.PromptProvenanceSpan(sequence_id=b.sequence_id, offset=4, length=1)
        datum = types.Datum(
            model_input=prompt,
            loss_fn_inputs={
                "target_tokens": [2, *a.tokens, 3, *b.tokens],
                "logprobs": [0.0, *a.logprobs, 0.0, *b.logprobs],
                "advantages": [0.0, 0.0, 0.0, 0.0, -1.0],
            },
        ).with_provenance(
            model_input=[types.PromptProvenanceSpan(sequence_id=a.sequence_id, length=2), first, tool],
            loss_fn_inputs=[
                types.PromptProvenanceSpan(sequence_id=a.sequence_id, offset=1, length=1),
                first,
                tool,
                types.SampledProvenanceSpan(sequence_id=b.sequence_id, length=1),
            ],
        )
        config = {"kl_coeff": 0.03, "kl_estimator": "k3"}
        future = await training.forward_backward_async([datum], "stable_reinforce", config)
        await future

    assert all(body["capture_stability_info"] for body in transport.samples)
    (post,) = transport.training
    assert post["loss"]["score_centering_params"] == {
        "kl_coeff": 0.03,
        "kl_estimator": "SCORE_CENTERING_KL_ESTIMATOR_K3",
    }
    (sample,) = post["samples"]
    assert sample["stability_info_segments"] == [
        {"key": "opaque/first", "offset": 1, "length": 2},
        {"key": "opaque/second", "offset": 4, "length": 1},
    ]
    inputs = sample["loss_fn_inputs"]
    assert inputs["logprobs"]["data"] == [0.0, -0.5, -0.25, 0.0, -0.125]
    # The first turn still contributes to KL even though its advantage is zero.
    assert inputs["weights"] == {"dtype": "float32", "data": [0.0, 1.0, 1.0, 0.0, 1.0]}


def test_recording_is_local_to_the_published_sampler_and_excludes_prompt_scoring() -> None:
    plain = {"tokens": [10], "logprobs": [-0.5]}
    transport = _Transport(_FIRST, plain, plain)
    with transport.session() as session:
        training = _training_client(session)
        recording = training.save_weights_and_get_sampling_client(record_stability_info=True)
        recording.sample(_PROMPT, 1, _PARAMS).result()
        assert recording.compute_logprobs(_PROMPT).result() == [None, -0.5]
        ordinary = training.save_weights_and_get_sampling_client()
        ordinary.sample(_PROMPT, 1, types.SamplingParams(temperature=0.0, max_tokens=1)).result()

    recorded, scoring, unrecorded = transport.samples
    assert recorded["capture_stability_info"] is True
    assert "capture_stability_info" not in scoring
    assert "capture_stability_info" not in unrecorded


def test_recording_fails_when_any_sequence_lacks_a_capture_key() -> None:
    transport = _Transport(_FIRST, {"tokens": [20], "logprobs": [-0.125]})
    with transport.session() as session:
        sampler = _training_client(session).save_weights_and_get_sampling_client(record_stability_info=True)
        with pytest.raises(RuntimeError, match="capture_key"):
            sampler.sample(_PROMPT, 2, _PARAMS).result()
