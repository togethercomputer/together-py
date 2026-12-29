# Changelog

## [3.8.0](https://github.com/togethercomputer/together-py/compare/v3.7.0...v3.8.0) (2026-12-29)


### Features

* **cli:** add model_name and traffic_weight to jig deploy config ([#691](https://github.com/togethercomputer/together-py/issues/691)) ([220cec1](https://github.com/togethercomputer/together-py/commit/220cec1669eba4599cba971d55699f0401e75988))
* **rl:** add resume_from_checkpoint_ref to training sessions ([#213](https://github.com/togethercomputer/together-py/issues/213)) ([f8f4c62](https://github.com/togethercomputer/together-py/commit/f8f4c62fc1d96a509ebd50636b9cda31110fa32c))
* **rl:** support Score Centering in post-training clients ([#208](https://github.com/togethercomputer/together-py/issues/208)) ([819429c](https://github.com/togethercomputer/together-py/commit/819429cb870ac440a9bdd10a1673ec23953d4633))
* **tinker:** support StableReinforce with Score Centering ([#210](https://github.com/togethercomputer/together-py/issues/210)) ([1afc001](https://github.com/togethercomputer/together-py/commit/1afc001359e4544d60e52bebe479b22301e65876))


### Bug Fixes

* Ensure CLI operations that write to disk are validated and resolve to requested destination ([#711](https://github.com/togethercomputer/together-py/issues/711)) ([22ac032](https://github.com/togethercomputer/together-py/commit/22ac0328da313fbd5c7ed7530f79fa4b83b0a841))

## [3.7.0](https://github.com/togethercomputer/together-py/compare/v3.6.0...v3.7.0) (2026-12-11)


### Features

* **billing:** add organization billing usage endpoint ([5980515](https://github.com/togethercomputer/together-py/commit/5980515a76947236e09cfdcec57ade22ad58a7a5))
* **cli:** `tg models configs ls --channel` and a Channels column [MLE-9331] ([419a990](https://github.com/togethercomputer/together-py/commit/419a990f368dd850e1c7f9ba590c7baf5c78d6ea))
* **cli:** identify CLI API requests ([#707](https://github.com/togethercomputer/together-py/issues/707)) ([31ec2ca](https://github.com/togethercomputer/together-py/commit/31ec2caa11e75e601ff01e793bf1afd577e9ae24))
* **cli:** tg models configs ls --channel and a Channels column ([#203](https://github.com/togethercomputer/together-py/issues/203)) ([419a990](https://github.com/togethercomputer/together-py/commit/419a990f368dd850e1c7f9ba590c7baf5c78d6ea))
* **configs:** add release channel filter and membership to model config listing ([285a912](https://github.com/togethercomputer/together-py/commit/285a9125862f3bc1e216ceee57c007ac14e91ee2))
* **files:** document account standing errors on file upload ([3d8342a](https://github.com/togethercomputer/together-py/commit/3d8342a42b591e8131d22ba4c08543b99f296f57))
* **fine-tuning:** Update CLI download command to download checkpoints from the model registry ([#704](https://github.com/togethercomputer/together-py/issues/704)) ([abaeb62](https://github.com/togethercomputer/together-py/commit/abaeb6200c7b3a8ade136664eecbd4c2ceb5f948))
* **responses:** add OpenAI Responses API endpoint spec ([8ab2879](https://github.com/togethercomputer/together-py/commit/8ab2879ef41a3cb54c01fa3af7cd11bdb27f1834))
* split billing usage line items into usage and fixed variants ([ca203b5](https://github.com/togethercomputer/together-py/commit/ca203b5624d0352cded12cf4d2215452e531e6c3))


### Bug Fixes

* **cli:** drop the serverless config channel option ([#206](https://github.com/togethercomputer/together-py/issues/206)) ([bc426fe](https://github.com/togethercomputer/together-py/commit/bc426fee2e2d42cb83e8b8f19652de94ceedc899))
* **cli:** drop the serverless config channel option [MLE-9331] ([bc426fe](https://github.com/togethercomputer/together-py/commit/bc426fee2e2d42cb83e8b8f19652de94ceedc899))
* isolate CLI self-upgrade from the project directory ([#712](https://github.com/togethercomputer/together-py/issues/712)) ([a1bc0dc](https://github.com/togethercomputer/together-py/commit/a1bc0dcfbb3d1d878e59fc5a9a83127efd81884b))
* **jig:** trust the API, not .jig.json, for registry and file writes (MYTH-695) ([#710](https://github.com/togethercomputer/together-py/issues/710)) ([ad7421e](https://github.com/togethercomputer/together-py/commit/ad7421edea915f0263c72f86d201cfda325631f3))
* **security:** verify TLS against the real host for underscore base URLs ([#713](https://github.com/togethercomputer/together-py/issues/713)) ([cec8935](https://github.com/togethercomputer/together-py/commit/cec89358c11f98e0531ac97df38a263fa7facf50))
* **whoami:** remove the unused 504 response ([80373e4](https://github.com/togethercomputer/together-py/commit/80373e4dc054965db19abd122a72a3a91edfa71d))


### Performance Improvements

* **rl:** send operation requests up to 2 MiB directly ([#205](https://github.com/togethercomputer/together-py/issues/205)) ([bea65c7](https://github.com/togethercomputer/together-py/commit/bea65c7bf9e9317fb79000fbb78157fb75d87c9d))


### Chores

* Add CODEOWNERS ([#207](https://github.com/togethercomputer/together-py/issues/207)) ([1c41a79](https://github.com/togethercomputer/together-py/commit/1c41a79f16e3a716f445e9723a48771a10b6c688))


### Documentation

* remove deprecated Orpheus model from speech schema (MLE-9662) ([#829](https://github.com/togethercomputer/together-py/issues/829)) ([a2b4187](https://github.com/togethercomputer/together-py/commit/a2b418793c34d17abf7908083f79de1d9f93b60b))
* **responses:** set store and background response examples to false ([c381c50](https://github.com/togethercomputer/together-py/commit/c381c509792a985aeeb36e56a6c77e950b26fc8a))
* **responses:** shorten the stateless note on create response ([65d8e84](https://github.com/togethercomputer/together-py/commit/65d8e8404dcad35be2ff02d7c2085e291b496a92))
* **whoami:** document organization API key responses ([325a0a9](https://github.com/togethercomputer/together-py/commit/325a0a90f7155c0480ce3f41461a48fdc1d4d7aa))

## [3.6.0](https://github.com/togethercomputer/together-py/compare/v3.5.0...v3.6.0) (2026-12-01)


### Features

* **cli:** add --detach to endpoints update ([#696](https://github.com/togethercomputer/together-py/issues/696)) ([6bea707](https://github.com/togethercomputer/together-py/commit/6bea707323694722794ef8260a2e5b6698c3c526))
* **cli:** set and remove an endpoint's IP allowlist ([#204](https://github.com/togethercomputer/together-py/issues/204)) ([0fd2572](https://github.com/togethercomputer/together-py/commit/0fd257299fe78abcc8f6a788f3a3fd69e84fc99f))
* **endpoints:** add ipAllowlist to endpoint create and update ([08c147a](https://github.com/togethercomputer/together-py/commit/08c147a9daea271c6cc316a3dcd32312a226a097))


### Bug Fixes

* **billing:** deprecate the ignored organization_id usage filter ([5e86364](https://github.com/togethercomputer/together-py/commit/5e863640741ec937fa38c83d9981ada8ce3ccefe))

## [3.5.0](https://github.com/togethercomputer/together-py/compare/v3.4.0...v3.5.0) (2026-11-25)


### Features

* **cli:** Add placement flags to endpoint CLI for creating a/b and shadow deployments ([#693](https://github.com/togethercomputer/together-py/issues/693)) ([2aa3cba](https://github.com/togethercomputer/together-py/commit/2aa3cba9ce502b7e5144bd9d61c0d541c2d65bc0))

## [3.4.0](https://github.com/togethercomputer/together-py/compare/v3.3.0...v3.4.0) (2026-11-24)


### Features

* **deployments:** add model_name to deployment create, update, and response ([ce3ee10](https://github.com/togethercomputer/together-py/commit/ce3ee10ac70156ff0220b2cd8e395a69ab237252))
* **deployments:** add traffic_weight to deployments ([a24ff4f](https://github.com/togethercomputer/together-py/commit/a24ff4ff075958af71ac3e8ac71420e1c6872b83))
* send deploy.experimental replica_size from jig to the deployments api ([#687](https://github.com/togethercomputer/together-py/issues/687)) ([4ea96c5](https://github.com/togethercomputer/together-py/commit/4ea96c5a5f92e2646c0d6768357d661ab8378727))
* **videos:** tell callers when their video will likely be ready ([0f7e7a4](https://github.com/togethercomputer/together-py/commit/0f7e7a404aed391a49d198453083b1d37be51f45))


### Bug Fixes

* **cli:** keep jig image digest stable across git commits ([#692](https://github.com/togethercomputer/together-py/issues/692)) ([4ad0e5d](https://github.com/togethercomputer/together-py/commit/4ad0e5d5568843610a3628860cb06e664d64f360))

## [3.3.0](https://github.com/togethercomputer/together-py/compare/v3.2.1...v3.3.0) (2026-11-18)


### Features

* **cli:** add placement_group and regions to jig deploy config ([#679](https://github.com/togethercomputer/together-py/issues/679)) ([ae74b29](https://github.com/togethercomputer/together-py/commit/ae74b29e2d3a4a7d66f74727a5070435d1e6fa92))
* **cli:** label generator-only model resources in `tg training` ([#678](https://github.com/togethercomputer/together-py/issues/678)) ([afe221e](https://github.com/togethercomputer/together-py/commit/afe221e78c6cfe10022cb5006b595a68b6395ef2))
* **rl:** run the Tinker-compatible client on tinker 0.39.0 ([#198](https://github.com/togethercomputer/together-py/issues/198)) ([d25d297](https://github.com/togethercomputer/together-py/commit/d25d2978bd165319391e949fef697981711cb30f))

## [3.2.1](https://github.com/togethercomputer/together-py/compare/v3.2.0...v3.2.1) (2026-11-17)


### Bug Fixes

* **rl:** force-stop model-resource cleanup and fail loudly when unconfirmed ([#200](https://github.com/togethercomputer/together-py/issues/200)) ([0cc79c9](https://github.com/togethercomputer/together-py/commit/0cc79c9d1ccabe4598cfa6229472b86a230343a7))


### Chores

* **cli:** Update evals CLI to handle service discontinue ([#682](https://github.com/togethercomputer/together-py/issues/682)) ([1da10fa](https://github.com/togethercomputer/together-py/commit/1da10fa8c0499bb48bdc672d4dadfe4f9f7894a8))
* **evals:** mark evaluation endpoints deprecated with 410 Gone ([06bd76e](https://github.com/togethercomputer/together-py/commit/06bd76ea6379d8ec5fc37af1079670a0c6954702))


### Documentation

* **whoami:** add a response example for each caller type ([af22aa7](https://github.com/togethercomputer/together-py/commit/af22aa77079595d4b978229b7bee3f719033ca7f))

## [3.2.0](https://github.com/togethercomputer/together-py/compare/v3.1.1...v3.2.0) (2026-11-16)


### Features

* **cli:** add --max-surge to endpoint rollouts ([#676](https://github.com/togethercomputer/together-py/issues/676)) ([f3e407b](https://github.com/togethercomputer/together-py/commit/f3e407b01ce3ce4fc4b4978443f18e87a347324c))
* **cli:** add --max-unavailable to tg endpoints rollout ([#677](https://github.com/togethercomputer/together-py/issues/677)) ([322fcb8](https://github.com/togethercomputer/together-py/commit/322fcb83566a2676c914274503ac54947cb500e0))
* **cli:** add retrieve for model configs ([#671](https://github.com/togethercomputer/together-py/issues/671)) ([4691be0](https://github.com/togethercomputer/together-py/commit/4691be03fb9c49ccb8d97c3b7f4ee5dfe03d27c4))
* **cli:** fall back to an org lookup from `tg models get` ([#673](https://github.com/togethercomputer/together-py/issues/673)) ([7438cdf](https://github.com/togethercomputer/together-py/commit/7438cdf867e0e90ad68257294b9e391e5c8425f2))
* **cli:** show post-training checkpoint artifact revisions ([#641](https://github.com/togethercomputer/together-py/issues/641)) ([f40e124](https://github.com/togethercomputer/together-py/commit/f40e124399fe651150a0216289fcfa3cc0d473b4))
* **deployments:** add placement_group and regions to deployment config ([926dd78](https://github.com/togethercomputer/together-py/commit/926dd78b620d07f0956f7e96000aa680e2dc9734))
* **deployments:** add servingState to deployment adapter entries ([653dfc5](https://github.com/togethercomputer/together-py/commit/653dfc5236adac9dce9e71ac9965407d6a105707))
* **models:** add created_at sort and model timestamps ([88196b3](https://github.com/togethercomputer/together-py/commit/88196b3a367badeb308efcbdbab50395049f133d))
* **models:** add organization model retrieve endpoint to SDK ([6238cf9](https://github.com/togethercomputer/together-py/commit/6238cf9c61b6137573048ffe7be3e165365915fe))
* **rl:** add num_trainer_replicas for generator-only model resources ([8bd9d0b](https://github.com/togethercomputer/together-py/commit/8bd9d0b5b1458fdb873be0de6628a32b2ee5c669))
* **rl:** add rollout time and price estimate ([2a1bd50](https://github.com/togethercomputer/together-py/commit/2a1bd504b712caedeaa88e9a2cc1a84f6fb1c257))
* **rollout:** bound a step's target raise with maxSurge ([f90c787](https://github.com/togethercomputer/together-py/commit/f90c7875daa7075027856b095b720af4e5178602))
* **rollout:** document maxUnavailable serving allowance ([5ff4d67](https://github.com/togethercomputer/together-py/commit/5ff4d67b26ab9f5a46bb4c04a37e0c9b0c5c0330))
* **supported-models:** expose unitPrices for non-token serverless pricing ([96c865e](https://github.com/togethercomputer/together-py/commit/96c865e6bf40af55f87cb9c861fdbda1c4b2b2f1))


### Bug Fixes

* **cli:** add GB200_NVL to clusters create GPU types ([#675](https://github.com/togethercomputer/together-py/issues/675)) ([2daed93](https://github.com/togethercomputer/together-py/commit/2daed93c06fb2363a3776fd47a2e0a845c5869a5))
* **cli:** classify status 130 as user abort ([#544](https://github.com/togethercomputer/together-py/issues/544)) ([3ebf2f2](https://github.com/togethercomputer/together-py/commit/3ebf2f2c6da75c2b01d4ff65111e32150aff23e0))
* **cli:** create clusters with an inline shared volume ([#648](https://github.com/togethercomputer/together-py/issues/648)) ([3ee2778](https://github.com/togethercomputer/together-py/commit/3ee27782cc3bbd1f315a92c4da0acb784c625a3f))
* **cli:** error and fail when the base URL still ends in the legacy /v1 ([#665](https://github.com/togethercomputer/together-py/issues/665)) ([8bff204](https://github.com/togethercomputer/together-py/commit/8bff204fca0e9399cfe6473b299b5c62b3918cac))
* **cli:** preserve existing-file upload diagnostic ([#638](https://github.com/togethercomputer/together-py/issues/638)) ([10a703c](https://github.com/togethercomputer/together-py/commit/10a703c26672ce648a1154c0c718764154a99c4b))
* **cli:** send endpoint event types as repeated query params ([#646](https://github.com/togethercomputer/together-py/issues/646)) ([e8498ea](https://github.com/togethercomputer/together-py/commit/e8498ea0af2c5db98d491b6fea5e45cd5e87f42b))
* **cli:** use generated jig secret ttl parameters ([#659](https://github.com/togethercomputer/together-py/issues/659)) ([3972fd0](https://github.com/togethercomputer/together-py/commit/3972fd0847308e3fa01304f52a35f8179dbef498))
* **clusters:** rename GB200_SXM GPU type to GB200_NVL ([b904e20](https://github.com/togethercomputer/together-py/commit/b904e202033189f8bfed566d3dd92610c65a6d2a))
* **rl:** Only close model resources we create ([#202](https://github.com/togethercomputer/together-py/issues/202)) ([cc9c07c](https://github.com/togethercomputer/together-py/commit/cc9c07c384010b803dc3a3b9a766d67f28288fdc))


### Documentation

* **cli:** drop stale expert-module LoRA note ([#668](https://github.com/togethercomputer/together-py/issues/668)) ([40d357a](https://github.com/togethercomputer/together-py/commit/40d357a66cc375c48e7320c94d531792ef3824f0))

## [3.1.1](https://github.com/togethercomputer/together-py/compare/v3.1.0...v3.1.1) (2026-11-04)


### Bug Fixes

* **ft:** Update fine_tuning.create to reference the correct url after the base url change ([#669](https://github.com/togethercomputer/together-py/issues/669)) ([4d103de](https://github.com/togethercomputer/together-py/commit/4d103de17125bc7ca3b4c2a87dfa2d7cd4e2647a))


### Chores

* **rl:** Drop the stale expert-module note from lora_trainable_modules ([6055eb1](https://github.com/togethercomputer/together-py/commit/6055eb16fe8adcc7bd742853ef5359d864481705))

## [3.1.0](https://github.com/togethercomputer/together-py/compare/v3.0.0...v3.1.0) (2026-11-03)


### Features

* **clusters:** add GB200 GPU cluster type ([baacd65](https://github.com/togethercomputer/together-py/commit/baacd659d8279122e38c68c4e8b878c91eaf7c5b))
* **jig:** stop storing the user's api key as a deployment secret in jig ([#654](https://github.com/togethercomputer/together-py/issues/654)) ([588f882](https://github.com/togethercomputer/together-py/commit/588f88273398ddc42de663de02f65aca7edbed59))
* **openapi:** add applied_credit to billing usage line items ([704cfc2](https://github.com/togethercomputer/together-py/commit/704cfc2a75ba61666803c9f6b33f9baaf7e003a7))
* **rl/mosh-5822:** rename timeout to ready_timeout on ModelResourcesClient.create ([#194](https://github.com/togethercomputer/together-py/issues/194)) ([3428f80](https://github.com/togethercomputer/together-py/commit/3428f80887121c5715f670f3cffa71b2ed482c12))
* **rl:** add inactive_timeout and extend_expiry to ModelResourcesClient ([#193](https://github.com/togethercomputer/together-py/issues/193)) ([860ec13](https://github.com/togethercomputer/together-py/commit/860ec13fe9ce4a9440dbd97619d7e05c3017807f))
* **rl:** add methods to extend and manage model resources expiry ([1023fd1](https://github.com/togethercomputer/together-py/commit/1023fd1906308d1e8314e2dec255128051395a18))
* **rl:** inactive_timeout and extend-expiry in seconds ([20689a3](https://github.com/togethercomputer/together-py/commit/20689a3005d3474d2351db19514caf0ed069eba6))
* **secrets:** Add parameters for secret expiry ttl ([ae71634](https://github.com/togethercomputer/together-py/commit/ae71634495cd77ba5a35ce230f0c8ad881188771))


### Bug Fixes

* **cli:** read secret expiry as datetime now that the sdk types it ([#662](https://github.com/togethercomputer/together-py/issues/662)) ([edef002](https://github.com/togethercomputer/together-py/commit/edef002ac2b5fa6706644ec3eec934124be76190))
* **clusters:** Update add-on specs ([cf0549a](https://github.com/togethercomputer/together-py/commit/cf0549a9d06fc812aaed928321a69f608a1c1bda))
* **endpoints:** Remove config validation logic when deploying models with an explicity config id ([#666](https://github.com/togethercomputer/together-py/issues/666)) ([388f54f](https://github.com/togethercomputer/together-py/commit/388f54f4ebdcdbf2cbc86c4138f63c024da8ecff))

## [3.0.0](https://github.com/togethercomputer/together-py/compare/v2.42.0...v3.0.0) (2026-10-22)


### ⚠ BREAKING CHANGES

* **sdk:** Remove all previously deprecated parameters
* **sdk:** Promote `organization` resources to stable. If you previously accessed this via `beta.organization` you will now access directly as `.organization`
* **sdk:** Update `.whoami` version which now supports different auth identities
* **sdk:** Remove decommissioned Together Code Interpreter APIs
* **sdk:** Removed `/v1` from the client baseURL. This will affect users who have used an override of the baseURL on the client. 
* **models:** Promoted the prior `beta.models` our of beta. The prior versions SDK methods and CLI commands have been removed.
* **endpoints:** Promoted the prior `beta.endpoints` our of beta. The prior versions SDK methods and CLI commands have been removed.
* **cli:** drop `--remediation-id` from remediations create ([#656](https://github.com/togethercomputer/together-py/issues/656))
* **sdk:** Removed the temporary beta clusters import shim.
* **sdk:** Removed the temporary post training import shim. To use the Post Training SDK, the import path is:
  * `from together.post_training` or `from together.post_training.tinker` for the Tinker compatible SDK ([#184](https://github.com/togethercomputer/together-py/issues/184))
* **chat.completions:** Move chat completions to the faster `https://api-inference.together.ai` host.

## [2.42.0](https://github.com/togethercomputer/together-py/compare/v2.41.0...v2.42.0) (2026-10-18)


### Features

* **cli:** delete adapter attachments with `tg beta endpoints rm dad_*` ([#647](https://github.com/togethercomputer/together-py/issues/647)) ([d2bc986](https://github.com/togethercomputer/together-py/commit/d2bc986275d54f2b7dd5e9d16347b1b50288dc5f))
* **cli:** name FP4 inputs with model object ids ([#650](https://github.com/togethercomputer/together-py/issues/650)) ([3b60477](https://github.com/togethercomputer/together-py/commit/3b604777e4daea39fe6a46c2c550f5421bb738ab))


### Bug Fixes

* **cli:** upgrade with the together[cli] extra ([#645](https://github.com/togethercomputer/together-py/issues/645)) ([5f22a56](https://github.com/togethercomputer/together-py/commit/5f22a566d22d135dccfcbb76901bca69bfdf0222))


### Performance Improvements

* **post-training:** Remove poll backoff ([#642](https://github.com/togethercomputer/together-py/issues/642)) ([690d6e7](https://github.com/togethercomputer/together-py/commit/690d6e79e27d43d2b6b40679ff4c216fd776e690))

## [2.41.0](https://github.com/togethercomputer/together-py/compare/v2.40.0...v2.41.0) (2026-10-12)


### Features

* **cli:** add `tg login` OIDC device authorization flow ([#132](https://github.com/togethercomputer/together-py/issues/132)) ([63e8046](https://github.com/togethercomputer/together-py/commit/63e80462981255af826a17ad68230a30869cca9f))
* **cli:** add `tg training fp4` commands for FP4 inference preparation (MOSH-5443) ([#179](https://github.com/togethercomputer/together-py/issues/179)) ([6998308](https://github.com/togethercomputer/together-py/commit/6998308cc97fb40ff3a36f3b53e0ca1161c11529))
* **cli:** add `tg training list` and `get` commands ([#627](https://github.com/togethercomputer/together-py/issues/627)) ([b8ae661](https://github.com/togethercomputer/together-py/commit/b8ae66193a3e7df6ed2fe8d151faa42e3cb8dfd0))
* **cli:** Support deploying LoRA adapters as multi-lora attachments or merged deployments ([#608](https://github.com/togethercomputer/together-py/issues/608)) ([66c9b77](https://github.com/togethercomputer/together-py/commit/66c9b777d02735967339139853bc08baea95df5f))
* **rl:** move the training SDK to together.post_training ([#634](https://github.com/togethercomputer/together-py/issues/634)) ([fb01780](https://github.com/togethercomputer/together-py/commit/fb0178059bb2e00be529c8050fcaa82642891003))

## [2.40.0](https://github.com/togethercomputer/together-py/compare/v2.39.0...v2.40.0) (2026-10-07)


### Features

* **cli:** alias tg beta models deploy to endpoints deploy ([#628](https://github.com/togethercomputer/together-py/issues/628)) ([8104894](https://github.com/togethercomputer/together-py/commit/81048943603fab8810955372f34b9fb5c5322cb3))
* **cli:** Default to JSON output when an agent is using the CLI ([#615](https://github.com/togethercomputer/together-py/issues/615)) ([22d7d8c](https://github.com/togethercomputer/together-py/commit/22d7d8ce609ea527ed9a3fb6e6269a4d140aff4f))
* **cli:** Promote clusters product out of beta ([#624](https://github.com/togethercomputer/together-py/issues/624)) ([a615aae](https://github.com/togethercomputer/together-py/commit/a615aae3a74c359d0ea2e4579626a1ff6fdf763d))
* **clusters:** Promote GPU clusters off beta! ([e91edd4](https://github.com/togethercomputer/together-py/commit/e91edd40ab0096f4548a1f98c7ade744be03e7cc))
* **endpoint:** Add adapter validation status fields ([d87e179](https://github.com/togethercomputer/together-py/commit/d87e179ed10a242f45a7765ec15483e3dfb6cfbd))
* **endpoints:** add supported model adapter mode field ([9c360f2](https://github.com/togethercomputer/together-py/commit/9c360f2a70eb89bb024dcb7a1e38c776c041c135))
* **jig:** add deployment revision and rollback APIs ([ce8a3d2](https://github.com/togethercomputer/together-py/commit/ce8a3d2bcf155cfa62dae258db5a95870aa49320))
* **jig:** add S3 volume origins ([e8d5411](https://github.com/togethercomputer/together-py/commit/e8d54115d99a8efbe049b0eb98c78b153f6a178d))
* **openapi:** expose deployment adapter id ([5fc2fe9](https://github.com/togethercomputer/together-py/commit/5fc2fe9d812cc2c275359789e501a8e7bf15bc7d))
* **projects:** add public list projects endpoint ([bbed43c](https://github.com/togethercomputer/together-py/commit/bbed43cc02d552f3edbf4612d1815d8ccabb2b89))
* **rl:** expose checkpoint type filter ([2132903](https://github.com/togethercomputer/together-py/commit/213290390fe8d3ec7d4993dd16ef2ecf22c94740))
* **rl:** remove resume_from_hf_checkpoint from training sessions (MOSH-5276) ([8a58342](https://github.com/togethercomputer/together-py/commit/8a583423116ecc3adab905da56e8fb8bffb9f310))


### Bug Fixes

* **cli:** align cluster create type aliases ([#626](https://github.com/togethercomputer/together-py/issues/626)) ([525f8eb](https://github.com/togethercomputer/together-py/commit/525f8eb0c89d1c78a139cc75cfe591fcc689aca4))
* **cli:** preserve batch and file failure diagnostics ([#617](https://github.com/togethercomputer/together-py/issues/617)) ([ee90199](https://github.com/togethercomputer/together-py/commit/ee90199cd46afb0d237b91d23b102f905b77097f))
* **stlc:** re-anchor custom-code tracking to staging main; seal partial builds ([e410e0e](https://github.com/togethercomputer/together-py/commit/e410e0e69fb86ea22330e47b625a24e9fc31c1e2))


### Documentation

* **endpoints:** Update rolling rollout description ([19eef41](https://github.com/togethercomputer/together-py/commit/19eef415cd12e343a1ef6440a539f00066e49004))
* **files:** document file upload filename limits ([66461bb](https://github.com/togethercomputer/together-py/commit/66461bb48774fcbd28ca7427a3198b379da7349c))
* **finetuning:** document fine-tune teardown response ([b5685ef](https://github.com/togethercomputer/together-py/commit/b5685ef8480f0366075d6e2b5b0cc069996be7d7))
* **rl:** document model resource quota rejection error code ([5134325](https://github.com/togethercomputer/together-py/commit/51343252dc30c324bf22ccc664957fac3ef8afb9))

## [2.39.0](https://github.com/togethercomputer/together-py/compare/v2.38.0...v2.39.0) (2026-10-01)


### Features

* **RL:** First release of the new Together Reinforcement Learning SDK
* **cli:** expose deployment concurrency limit ([#611](https://github.com/togethercomputer/together-py/issues/611)) ([4ea349e](https://github.com/togethercomputer/together-py/commit/4ea349ec1e6b4ed589cefc616c41e86527cc5134))
* **cli:** make `--debug` output structured and useful (ENG-92248) ([#536](https://github.com/togethercomputer/together-py/issues/536)) ([9c9c34e](https://github.com/togethercomputer/together-py/commit/9c9c34e47686344b996eaf19a7c470f72dcdecd6))
* **containers:** expose deployment model mounts field ([f09e80a](https://github.com/togethercomputer/together-py/commit/f09e80ac115be4813077150a944b22a5b1cad3a0))
* **endpoints:** expose deployment concurrency limit response ([e25fdb7](https://github.com/togethercomputer/together-py/commit/e25fdb7062429721b712799a90165b1f782ae686))
* **cli:** Create DCI volume from s3 origin using OIDC ([#612](https://github.com/togethercomputer/together-py/issues/612)) ([205cf5f](https://github.com/togethercomputer/together-py/commit/205cf5fb3a43c5975080f8d00c8601faef5647b0))


### Bug Fixes

* **cli:** accept list-revisions model command ([#607](https://github.com/togethercomputer/together-py/issues/607)) ([dec5e4b](https://github.com/togethercomputer/together-py/commit/dec5e4b0d414ac535f004e5c35da266fd35854ec))
* **cli:** Update internals for jig model mounts logic ([#610](https://github.com/togethercomputer/together-py/issues/610)) ([72b18de](https://github.com/togethercomputer/together-py/commit/72b18deae064de574fb6d74f9e42b080397df2a1))

## [2.38.0](https://github.com/togethercomputer/together-py/compare/v2.37.0...v2.38.0) (2026-09-26)


### Features

* **cli:** show [cli] extras install tip after commands ([#590](https://github.com/togethercomputer/together-py/issues/590)) ([4ddbbbe](https://github.com/togethercomputer/together-py/commit/4ddbbbe472ebfe1da190295fb50459a092bf746c))
* **rl:** Add SDK methods for the new Reinforcement Learning product ([02ff914](https://github.com/togethercomputer/together-py/commit/02ff9141d392919818e3b7f00109809760b4210c))


### Bug Fixes

* **Endpoints CLI:** Ensure compatibility when deploying with specific model configs ([#591](https://github.com/togethercomputer/together-py/issues/591)) ([f86e209](https://github.com/togethercomputer/together-py/commit/f86e2090c238954abb503a99e9191e999ad44ccf))
* **Endpoints CLI:** Simplified the logic when deleting deployments ([#589](https://github.com/togethercomputer/together-py/issues/589)) ([c82b2c4](https://github.com/togethercomputer/together-py/commit/c82b2c484a37bb6ca7a7588e06a6fa64e7cb997f))

## [2.37.0](https://github.com/togethercomputer/together-py/compare/v2.36.0...v2.37.0) (2026-09-25)


### Features

* **clusters:** Add shared volume cluster pinning ([ed00cae](https://github.com/togethercomputer/together-py/commit/ed00cae2c177ea27f009064cacf95a54e983d9cd))


### Chores

* Pin dependencies ot major versions ([#604](https://github.com/togethercomputer/together-py/issues/604)) ([d9f0eb3](https://github.com/togethercomputer/together-py/commit/d9f0eb3ed37b86203a757476fea6910d43ec9566))


## [2.36.0](https://github.com/togethercomputer/together-py/compare/v2.35.0...v2.36.0) (2026-09-23)


### Features

* add deployment capacity type ([fed8a64](https://github.com/togethercomputer/together-py/commit/fed8a64a01b6d39687130273c1ec80b655d01806))
* **supported-models:** expose serverless pricing ([b0c7f91](https://github.com/togethercomputer/together-py/commit/b0c7f91e283a4b674c82be7558e69ddcadc46487))
* sync rollout preview landing band fields ([c44d1fe](https://github.com/togethercomputer/together-py/commit/c44d1fecddae0a6f214dd1a357206ec0719f8b8e))


### Bug Fixes

* **cli:** remove unsupported endpoint LoRA flag ([#592](https://github.com/togethercomputer/together-py/issues/592)) ([de6c2df](https://github.com/togethercomputer/together-py/commit/de6c2dff410dc364cf03a380c7fd381bff6c17a4))
* **endpoints:** Drop unsupported `enableLora` parameter from deployment schemas ([ea12a13](https://github.com/togethercomputer/together-py/commit/ea12a1354254225a6ece522a37271637598e5b48))

## [2.35.0](https://github.com/togethercomputer/together-py/compare/v2.34.0...v2.35.0) (2026-09-17)


### Features

* **cli:** expose beta deployment inactive timeout ([#582](https://github.com/togethercomputer/together-py/issues/582)) ([113f6d7](https://github.com/togethercomputer/together-py/commit/113f6d7d0e851d4468f7c3ec1d2eb06cdff074b1))
* **deployments:** Add inactiveTimeout to deployments ([#644](https://github.com/togethercomputer/together-py/issues/644)) ([3214971](https://github.com/togethercomputer/together-py/commit/3214971fb1bb39b8076da674deda7b16e3c2bf40))
* **deployments:** expose autoscaling policies and reset semantics (MLE-7727) ([00ff4e8](https://github.com/togethercomputer/together-py/commit/00ff4e8627f624f780fd19ca491796a0b6f0f812))
* **Rollouts CLI:** take optional disposition when cancelling a rollout ([#577](https://github.com/togethercomputer/together-py/issues/577)) ([d50b06d](https://github.com/togethercomputer/together-py/commit/d50b06d482d935d486961ebb090f5eed5f80f048))


### Bug Fixes

* **cli:** preserve rollout JSON failure telemetry ([#579](https://github.com/togethercomputer/together-py/issues/579)) ([edad445](https://github.com/togethercomputer/together-py/commit/edad44530eb2d392f563fedc83d9fda9a82e861a))
* use valid metric in rollout preview examples ([c3bc21f](https://github.com/togethercomputer/together-py/commit/c3bc21f585619ffd63a2ca1a69e8ff03796784ec))

## [2.34.0](https://github.com/togethercomputer/together-py/compare/v2.33.2...v2.34.0) (2026-09-15)


### Features

* **Rollouts:** Add SDK code for endpoint rollouts ([54b6b70](https://github.com/togethercomputer/together-py/commit/54b6b701f4e9db6e618f9813982a4cc99afef00b))
* **Rollouts CLI:** Add `beta endpoints rollout` command ([#77](https://github.com/togethercomputer/together-py/issues/77)) ([537859e](https://github.com/togethercomputer/together-py/commit/537859e9a5aacd7c427bc13a4e1662c02ac7efb8))
* **Deployments CLI:** add deployment compliance policy for hipaa requirements ([c5865fa](https://github.com/togethercomputer/together-py/commit/c5865fa53f83c87444cff05fc8bc1815c31c49d4))
* **Endpoints CLI:** add HIPAA placement flag for beta endpoints ([#568](https://github.com/togethercomputer/together-py/issues/568)) ([cc00709](https://github.com/togethercomputer/together-py/commit/cc00709c8bbf7f4507623cc0c8133db11679b3b8))



### Bug Fixes

* **CLI:** preserve beta command failure diagnostics ([#571](https://github.com/togethercomputer/together-py/issues/571)) ([b1ef04a](https://github.com/togethercomputer/together-py/commit/b1ef04acfd0f6371425cf0afebad0e78cbbc8ba7))
* **Files:** Fail parquet file validation when it is larger than the max file size validation ([#558](https://github.com/togethercomputer/together-py/issues/558)) ([0623132](https://github.com/togethercomputer/together-py/commit/06231321be3bf91e769733f34d8b199d6952ac79))


## [2.33.2](https://github.com/togethercomputer/together-py/compare/v2.32.0...v2.33.2) (2026-09-10)


### Features

* **CLI:** add `list`/`delete` aliases for beta endpoints `ls`/`rm` (ENG-92294) ([#538](https://github.com/togethercomputer/together-py/issues/538)) ([b071670](https://github.com/togethercomputer/together-py/commit/b0716705a031bb9a34aa95717149722461a72e7e))
* **CLI:** add `tg batches` commands for the batch API ([#525](https://github.com/togethercomputer/together-py/issues/525)) ([013976d](https://github.com/togethercomputer/together-py/commit/013976dd92b9cb0ebb8d0e0a0f7e1a5b9b12d116))
* **Jig CLI:** introduce ExperimentalConfig for experimental opt-in features ([#543](https://github.com/togethercomputer/together-py/issues/543)) ([d653373](https://github.com/togethercomputer/together-py/commit/d6533731a811be30966ea9233d0322cf14120ca4))
* **Endpoints:** List enum values for endpoint scaling metric values ([be959b2](https://github.com/togethercomputer/together-py/commit/be959b278bd07913aa7f76b096f68e8ddb12d302))
* **Jig CLI:** call prewarm API after volume upload and image build ([#535](https://github.com/togethercomputer/together-py/issues/535)) ([b436f0c](https://github.com/togethercomputer/together-py/commit/b436f0ce35aa9001ee02b2eb5e2cf28346e54b6a))
* **Evals CLI:** show files upload progress during evals create ([#534](https://github.com/togethercomputer/together-py/issues/534)) ([37ddff1](https://github.com/togethercomputer/together-py/commit/37ddff1fd7c5f313cde527adcf0c37a816a1b605))


### Bug Fixes

* **CLI:** accept active sessions autoscaling metric ([#561](https://github.com/togethercomputer/together-py/issues/561)) ([6012a84](https://github.com/togethercomputer/together-py/commit/6012a84f8e400f709a17d2b0cdc4053a9677f20a))
* **CLI:** classify broken pipes as user aborts ([#559](https://github.com/togethercomputer/together-py/issues/559)) ([ac444a5](https://github.com/togethercomputer/together-py/commit/ac444a5efe886fed81a4389d7c71ebdfd80b2b9b))
* **CLI:** preserve autoscaling validation diagnostics ([#553](https://github.com/togethercomputer/together-py/issues/553)) ([2abd3d0](https://github.com/togethercomputer/together-py/commit/2abd3d05fb389c081582b2e0535737abe8e90101))
* **CLI:** preserve empty failure diagnostics ([#554](https://github.com/togethercomputer/together-py/issues/554)) ([650c00a](https://github.com/togethercomputer/together-py/commit/650c00af2072bb40d3003fefb659b32012da7c29))
* **CLI:** preserve endpoint API failure diagnostics ([#537](https://github.com/togethercomputer/together-py/issues/537)) ([ba27d45](https://github.com/togethercomputer/together-py/commit/ba27d450eae86f4eafb9d91e8191a0863af9142c))
* **CLI:** preserve endpoint creation diagnostics ([#541](https://github.com/togethercomputer/together-py/issues/541)) ([4641ddf](https://github.com/togethercomputer/together-py/commit/4641ddf3b624322bcd5456628549305069b6e463))
* **CLI:** preserve endpoint deletion failure diagnostics ([#533](https://github.com/togethercomputer/together-py/issues/533)) ([6c706ae](https://github.com/togethercomputer/together-py/commit/6c706aedea354a404a0cc5155bf16ffc315f4b01))
* **CLI:** preserve missing API key diagnostic ([#552](https://github.com/togethercomputer/together-py/issues/552)) ([3a34161](https://github.com/togethercomputer/together-py/commit/3a341610fb8c01336d89cada490832df491b35ab))
* **CLI:** preserve missing argument diagnostics ([#549](https://github.com/togethercomputer/together-py/issues/549)) ([d98ddc1](https://github.com/togethercomputer/together-py/commit/d98ddc1b539e28a8506d63de881508bbf01d4745))
* **CLI:** preserve model download diagnostics ([#555](https://github.com/togethercomputer/together-py/issues/555)) ([f6eb1cf](https://github.com/togethercomputer/together-py/commit/f6eb1cf24c4ebf53d3728a03bb7433ef3b527192))
* **cli:** preserve model upload rejection diagnostic ([#560](https://github.com/togethercomputer/together-py/issues/560)) ([e192907](https://github.com/togethercomputer/together-py/commit/e192907e3043495b7202d114db2c7a61804852aa))
* **CLI:** remove --scale-to-zero-window from beta endpoints ([#545](https://github.com/togethercomputer/together-py/issues/545)) ([53710f9](https://github.com/togethercomputer/together-py/commit/53710f97d178523b37b87800aee449749b0a9424))
* **CLI:** show upload progress for batch submit ([#546](https://github.com/togethercomputer/together-py/issues/546)) ([5b23e37](https://github.com/togethercomputer/together-py/commit/5b23e375d3e4436821476f2f29e6fbb544a00d88))
* **CLI:** stabilize UnknownOptionError telemetry ([#539](https://github.com/togethercomputer/together-py/issues/539)) ([23c3498](https://github.com/togethercomputer/together-py/commit/23c34988cdc351b705a5dee85f2f21da2c8e4d84))
* **Finetuning CLI:** remove broken pagination on `list-events` command ([#540](https://github.com/togethercomputer/together-py/issues/540)) ([cd8018d](https://github.com/togethercomputer/together-py/commit/cd8018ddb910b66e8c62ade30034c3314487af0f))


### Chores

* **CLI:** drop `tqdm` dependency (DX-458) ([#523](https://github.com/togethercomputer/together-py/issues/523)) ([479dd6a](https://github.com/togethercomputer/together-py/commit/479dd6aec61141b18ff2b8da419846d9f9eec6cd))

## [2.32.0](https://github.com/togethercomputer/together-py/compare/v2.31.0...v2.32.0) (2026-08-26)


### Features

* **Endpoints CLI:** add `list`/`delete` aliases for beta endpoints `ls`/`rm` (ENG-92294) ([#538](https://github.com/togethercomputer/together-py/issues/538)) ([9a7c1e2](https://github.com/togethercomputer/together-py/commit/9a7c1e241ff6108be1eee9f5ae3f588c9a2a60bf))
* **Batches CLI:** add `tg batches` commands for the batch API ([#525](https://github.com/togethercomputer/together-py/issues/525)) ([f7d63e0](https://github.com/togethercomputer/together-py/commit/f7d63e07b42b7ed8b5f2107aa5c540ec49734bcf))
* **Jig CLI:** call prewarm API after volume upload and image build ([#535](https://github.com/togethercomputer/together-py/issues/535)) ([371ae93](https://github.com/togethercomputer/together-py/commit/371ae939bd3d8c860765cd2cf5be7adc7def8f04))
* **Evals CLI:** show files upload progress during evals create ([#534](https://github.com/togethercomputer/together-py/issues/534)) ([0b51221](https://github.com/togethercomputer/together-py/commit/0b51221b9c841064c736fcd50da1279a6fed65bf))


### Bug Fixes

* **CLI:** preserve controlled Jig failure diagnostics ([#529](https://github.com/togethercomputer/together-py/issues/529)) ([5b0412f](https://github.com/togethercomputer/together-py/commit/5b0412ffe2310a9c87e430e57c8d757fb8179821))
* **CLI:** preserve diagnostics in truncated telemetry ([#526](https://github.com/togethercomputer/together-py/issues/526)) ([4ee8806](https://github.com/togethercomputer/together-py/commit/4ee8806fdfd046b5b77e7ee3649b4ca8053c6095))
* **CLI:** preserve endpoint API failure diagnostics ([#537](https://github.com/togethercomputer/together-py/issues/537)) ([49f368b](https://github.com/togethercomputer/together-py/commit/49f368b36d1385f4cc45fd09beec0de6df3ad6de))
* **CLI:** preserve endpoint creation diagnostics ([#541](https://github.com/togethercomputer/together-py/issues/541)) ([a08d56c](https://github.com/togethercomputer/together-py/commit/a08d56cb38547a41d617b8411022b6fb8703dd8f))
* **CLI:** preserve endpoint deletion failure diagnostics ([#533](https://github.com/togethercomputer/together-py/issues/533)) ([cab1090](https://github.com/togethercomputer/together-py/commit/cab109099b4e2df59782f4c8692fa21ddd9633bb))
* **Endpoints CLI:** remove --scale-to-zero-window from beta endpoints ([#545](https://github.com/togethercomputer/together-py/issues/545)) ([0070438](https://github.com/togethercomputer/together-py/commit/007043898abef5f988e651b4ab46a16dbe682c2a))
* **CLI:** render numeric model revision fields ([#531](https://github.com/togethercomputer/together-py/issues/531)) ([d3bc330](https://github.com/togethercomputer/together-py/commit/d3bc330f48602f41d78af3a93bd3e79f9056d9be))
* **CLI:** stabilize UnknownOptionError telemetry ([#539](https://github.com/togethercomputer/together-py/issues/539)) ([9d23c56](https://github.com/togethercomputer/together-py/commit/9d23c562a17ade9b56dff2e37ec8e6cdb35d127c))
* **Endpoints CLI:** Rename models output label 'Inference Name' to 'Endpoint string' ([#530](https://github.com/togethercomputer/together-py/issues/530)) ([5bb08a5](https://github.com/togethercomputer/together-py/commit/5bb08a5164e7325cc12491b97a1865bced214fcb))
* **Finetuning CLI:** remove broken pagination on `list-events` command ([#540](https://github.com/togethercomputer/together-py/issues/540)) ([b88a85c](https://github.com/togethercomputer/together-py/commit/b88a85c9493212750b7375e02872457f211483e3))


### Chores

* **CLI:** drop `tqdm` dependency (DX-458) ([#523](https://github.com/togethercomputer/together-py/issues/523)) ([74cf947](https://github.com/togethercomputer/together-py/commit/74cf947446813468fd0ac75fcc1a25e2997cbe49))

## [2.31.0](https://github.com/togethercomputer/together-py/compare/v2.30.0...v2.31.0) (2026-08-12)


### Features

* **Models CLI:** Support model names for base model parameter in `tg beta models create` ([#506](https://github.com/togethercomputer/together-py/issues/506)) ([64a2c2c](https://github.com/togethercomputer/together-py/commit/64a2c2c608c6ac5ce7b5cd1dfaeb6217d4b696f3))
* **Models CLI:** Display supported model profile names in prompt flows ([#503](https://github.com/togethercomputer/together-py/issues/503)) ([7555e64](https://github.com/togethercomputer/together-py/commit/7555e64a1272c951b5eb8d9f6027fe6c0bb17c0a))
* **Jig CLI:** Warn about implicit volume version when there are multiple versions ([#521](https://github.com/togethercomputer/together-py/issues/521)) ([7db3db4](https://github.com/togethercomputer/together-py/commit/7db3db48db06d9ddec8848bf8ce1c1228ef25d73))
* **Clusters CLI:** Display configuration ID in `tg beta clusters list-regions` output ([#513](https://github.com/togethercomputer/together-py/issues/513)) ([4a52eed](https://github.com/togethercomputer/together-py/commit/4a52eedbe9cf8e5c195ef3ea82eba666710efa6d))
* **Endpoints CLI:** Display GPU and estimated price when deploying a new model ([#512](https://github.com/togethercomputer/together-py/issues/512)) ([4e17fa6](https://github.com/togethercomputer/together-py/commit/4e17fa6f7316b8a735109ab5ab3f08920975bc75))
* **Fine Tuning CLI:** add `tg ft model-limits` command ([#439](https://github.com/togethercomputer/together-py/issues/439)) ([4cf18b2](https://github.com/togethercomputer/together-py/commit/4cf18b2c1a182fc4e5abcec2b4ab1367cf1c982d))


### Bug Fixes

* **Fine Tuning CLI:** avoid crashing on timestamp boundaries ([#519](https://github.com/togethercomputer/together-py/issues/519)) ([f3152aa](https://github.com/togethercomputer/together-py/commit/f3152aadf8d92a5c7ece7b7f3eb4bed10522598e))
* **Fine Tuning CLI:** honor `--non-interactive` mode in delete command ([#518](https://github.com/togethercomputer/together-py/issues/518)) ([4992d76](https://github.com/togethercomputer/together-py/commit/4992d76785ac2883f5f6a05ec139e077946fdd25))
* **Jig CLI:** preserve Jig failure diagnostics in telemetry ([#514](https://github.com/togethercomputer/together-py/issues/514)) ([c6423c0](https://github.com/togethercomputer/together-py/commit/c6423c0d8e1194884086b2907c91618983b23246))
* **Models CLI:** support model names for `tg beta models configs --model` list filtering ([#500](https://github.com/togethercomputer/together-py/issues/500)) ([01d0105](https://github.com/togethercomputer/together-py/commit/01d01054dec583c03e9bd2b4ab8235a5a5f0b652))
* **CLI:** Tolerate unsupported terminal characters (notably for Windows OS) ([#501](https://github.com/togethercomputer/together-py/issues/501)) ([65eb647](https://github.com/togethercomputer/together-py/commit/65eb647739bd567c9f8f607350e4b347fac0d8af))
* **Clusters CLI:** skip cluster delete prompts when `--non-interactive` mode is set ([#502](https://github.com/togethercomputer/together-py/issues/502)) ([86fbe97](https://github.com/togethercomputer/together-py/commit/86fbe97678407d757cf4d8a94d2649445348e6c2))


### Chores

* bump detect-agent to 0.6.0 and remove unused dependencies ([#522](https://github.com/togethercomputer/together-py/issues/522)) ([abb6f5d](https://github.com/togethercomputer/together-py/commit/abb6f5dfdbafe5d5d63fe179d0f9e3553839d6ab))


### Documentation

* **audio:** correct direct-upload limit to 80 MB in descriptions ([a99b64b](https://github.com/togethercomputer/together-py/commit/a99b64b6244922df99acb9b4eb0c1f0a1e162b57))
* sync rollout OpenAPI defaults ([21213c2](https://github.com/togethercomputer/together-py/commit/21213c2f6cbca6e224f130ac8fa25f67ac267b55))

## [2.30.0](https://github.com/togethercomputer/together-py/compare/v2.29.0...v2.30.0) (2026-08-07)


### Features

* **cli:** add canonical NVIDIA version selector ([c6d7ea9](https://github.com/togethercomputer/together-py/commit/c6d7ea931006869f0855c7eb6a952eef97ebd16a))
* **cli:** Add B300 GPU to clusters create command ([#495](https://github.com/togethercomputer/together-py/issues/495)) ([d582b27](https://github.com/togethercomputer/together-py/commit/d582b2737be34aed25aa135364dc4c477ac9809d))
* **cli:** add beta endpoint events command ([#491](https://github.com/togethercomputer/together-py/issues/491)) ([6126bf8](https://github.com/togethercomputer/together-py/commit/6126bf8c2eab83ad5052051bcd9631216b2803fb))
* **cli:** add fine-tune tokenized dataset download ([#507](https://github.com/togethercomputer/together-py/issues/507)) ([0d678a6](https://github.com/togethercomputer/together-py/commit/0d678a6f3fd1851cf6ac2001bf294b26dc4cbaf1))
* **cli:** add NVIDIA catalog version selection ([d360f2a](https://github.com/togethercomputer/together-py/commit/d360f2a25ea47de5028ec2b76cf13537fbb73aa1))
* **fine-tuning:** sync tokenized dataset download OpenAPI ([f4b1b5e](https://github.com/togethercomputer/together-py/commit/f4b1b5e1b2a97d0b920a82c80ede4990789ae6ea))
* **cli:** add B300 GPU cluster type ([83d42e3](https://github.com/togethercomputer/together-py/commit/83d42e361599dc7540a5d8edc34153b4c8565ebd))
* **clusters:** sync reserved endpoint enums ([5b88316](https://github.com/togethercomputer/together-py/commit/5b88316f65619fe427c4ab6d1cd6f3d195c54d82))
* **clusters:** sync passive health check alert ordering ([b7bcd39](https://github.com/togethercomputer/together-py/commit/b7bcd39255a08dadc5bcc5222611ac51e181b1ab))


### Bug Fixes

* **cli:** avoid Unicode file status icons ([#493](https://github.com/togethercomputer/together-py/issues/493)) ([f2b00bd](https://github.com/togethercomputer/together-py/commit/f2b00bd03a45802ac958d4812bd782a286afd803))
* **cli:** keep JSON errors machine-readable ([b60eb19](https://github.com/togethercomputer/together-py/commit/b60eb192de926f52e5ce0ecdf50c08ef6284832c))
* **cli:** prefer NVIDIA version IDs in cluster help ([#498](https://github.com/togethercomputer/together-py/issues/498)) ([6eec5a5](https://github.com/togethercomputer/together-py/commit/6eec5a5a4e5ec85cb6fc7780cc5a70dcf18a8cbc))
* **cli:** preserve explicit legacy NVIDIA pairs ([8aa95c3](https://github.com/togethercomputer/together-py/commit/8aa95c345aacaf93859bbaa35c4325d45683970d))
* **cli:** Remove name parameter from `beta endpoints update` command ([#510](https://github.com/togethercomputer/together-py/issues/510)) ([65368c5](https://github.com/togethercomputer/together-py/commit/65368c5dd759e6d867fce904d4b15fce2adabb68))
* **cli:** search all shadow experiment pages ([#497](https://github.com/togethercomputer/together-py/issues/497)) ([7eca0da](https://github.com/togethercomputer/together-py/commit/7eca0da4f4848e976f4cdeb6cb803d3de7d15dd0))

### Chores

* **cli:** update fine-tuning LoRA option help ([#489](https://github.com/togethercomputer/together-py/issues/489)) ([7db37cf](https://github.com/togethercomputer/together-py/commit/7db37cf9372e0edb3c97c1ed387f5a7a4ff8d948))


### Documentation

* **cli:** sync shadow target eligibility help ([#494](https://github.com/togethercomputer/together-py/issues/494)) ([452669b](https://github.com/togethercomputer/together-py/commit/452669b432088400e7346ea889de74619ccfe66f))
* **openapi:** sync endpoint active rollout docs ([ce8ccc7](https://github.com/togethercomputer/together-py/commit/ce8ccc7c063e5a1957fbd8448964aadfeacd0504))
* **openapi:** sync rollout create defaults ([29c164e](https://github.com/togethercomputer/together-py/commit/29c164ef4c1d00827eee212a2cf38049120a0d74))
* sync endpoint events limit ([51fee0b](https://github.com/togethercomputer/together-py/commit/51fee0b328cf5921448a4d608abb4e14ab4dff0c))
* sync shadow target rollout guard ([15abe4b](https://github.com/togethercomputer/together-py/commit/15abe4bb03d6fe48ef7a872181dabbc32504995f))
* sync supported model profile name ([c14423b](https://github.com/togethercomputer/together-py/commit/c14423b0d48e790df9b969ff65df657a070cf08e))
