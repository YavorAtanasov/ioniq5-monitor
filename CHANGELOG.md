# Changelog

## [0.4.1](https://github.com/YavorAtanasov/ioniq5-monitor/compare/v0.4.0...v0.4.1) (2026-12-21)


### Bug Fixes

* energy counter sums daily stats since data start ([#53](https://github.com/YavorAtanasov/ioniq5-monitor/issues/53)) ([5aa0099](https://github.com/YavorAtanasov/ioniq5-monitor/commit/5aa0099bd4aee2070fcf1cd7580293f3ee62a9a6))

## [0.4.0](https://github.com/YavorAtanasov/ioniq5-monitor/compare/v0.3.0...v0.4.0) (2026-12-18)


### Features

* add charging forecast ([1bc7346](https://github.com/YavorAtanasov/ioniq5-monitor/commit/1bc7346f477158521b74c5d5dad8d63c76097660))
* add charging forecast ([562cb6b](https://github.com/YavorAtanasov/ioniq5-monitor/commit/562cb6b8c1d864a3f27ee2a28a5d0ab75e02e69c))

## [0.3.0](https://github.com/YavorAtanasov/ioniq5-monitor/compare/v0.2.2...v0.3.0) (2026-12-18)


### Features

* add unused API fields, weather and battery-health trend ([9b78361](https://github.com/YavorAtanasov/ioniq5-monitor/commit/9b78361162b927ab4649d65ff31d369df28218b0))
* add unused API fields, weather and battery-health trend ([ca55c36](https://github.com/YavorAtanasov/ioniq5-monitor/commit/ca55c36093c09c83e7dbb85ec45b895b46f240b1))


### Bug Fixes

* Recent Trips table failing on the string start_time field ([3fd451c](https://github.com/YavorAtanasov/ioniq5-monitor/commit/3fd451c88b038fd531bd9c2af12d345ed7606eee))

## [0.2.2](https://github.com/YavorAtanasov/ioniq5-monitor/compare/v0.2.1...v0.2.2) (2026-12-15)


### Bug Fixes

* migration timing out on deletes on a Raspberry Pi ([67c94cc](https://github.com/YavorAtanasov/ioniq5-monitor/commit/67c94cce5983fb92d410eaad476a8a003f5abc8a))
* migration timing out on deletes on a Raspberry Pi ([f16f5a9](https://github.com/YavorAtanasov/ioniq5-monitor/commit/f16f5a9bd2aec9128dde9c2702392d54d8382914))

## [0.2.1](https://github.com/YavorAtanasov/ioniq5-monitor/compare/v0.2.0...v0.2.1) (2026-12-15)


### Bug Fixes

* **deps:** move to Python 3.13 and update hyundai_kia_connect_api ([5985a6e](https://github.com/YavorAtanasov/ioniq5-monitor/commit/5985a6e2d943c7e9d5889730c63b423930801e46))
* **deps:** move to Python 3.13 and update hyundai_kia_connect_api ([317ee08](https://github.com/YavorAtanasov/ioniq5-monitor/commit/317ee08a840dd0d80b13125f6944890c42565732))

## [0.2.0](https://github.com/YavorAtanasov/ioniq5-monitor/compare/v0.1.0...v0.2.0) (2026-12-15)


### Features

* fixes and improvements from full project review ([5e7dc7c](https://github.com/YavorAtanasov/ioniq5-monitor/commit/5e7dc7c0e9090e1b398034118cdb14a9c1604934))
* show driving efficiency and a distance-weighted average ([cc4ae8a](https://github.com/YavorAtanasov/ioniq5-monitor/commit/cc4ae8af0a5c41177d9306b72acc5f2586e49a7d))
* show when the poller last ran ([ee19c62](https://github.com/YavorAtanasov/ioniq5-monitor/commit/ee19c62739d9377a537fcf9a7e00d337bfe341f0))


### Bug Fixes

* dashboard day offset, speed average and series names ([19e1bbe](https://github.com/YavorAtanasov/ioniq5-monitor/commit/19e1bbe4565f21648a702a28b6fcdff3a92c7b86))
* keep status points when one field changes type ([cfb3f1b](https://github.com/YavorAtanasov/ioniq5-monitor/commit/cfb3f1b3011c2547a6e66ea158aab40f14e3de22))
* label on/off states as Yes/No in state panels ([d49d80a](https://github.com/YavorAtanasov/ioniq5-monitor/commit/d49d80a0221b62340bd3048b58f69756b6486b88))
* poll trips by the car's local date and retry failed days ([f3cb6e8](https://github.com/YavorAtanasov/ioniq5-monitor/commit/f3cb6e835385b3374cb6878ec93bed3dad76bec8))
* retry login with backoff instead of crash-restarting ([9b00ea0](https://github.com/YavorAtanasov/ioniq5-monitor/commit/9b00ea0c010ec9bdadd96a620218c2b75bd72bda))
* show trip dates as dates in Recent Trips ([43fd52d](https://github.com/YavorAtanasov/ioniq5-monitor/commit/43fd52d5a5e198d1a9948f4a0e9dcbda44375209))
* slimmer non-root poller image ([41a277b](https://github.com/YavorAtanasov/ioniq5-monitor/commit/41a277b6af5ae6bb998309401a1feeda640a05d1))
* stamp daily stats and trips at local midnight ([d382f0f](https://github.com/YavorAtanasov/ioniq5-monitor/commit/d382f0f90e3dece45107dc04e9966f20bfb31f66))
* stop forcing a live refresh for daily energy stats ([3317f30](https://github.com/YavorAtanasov/ioniq5-monitor/commit/3317f3021286b4ba29c01b68d1eec45950354875))
* tag points with the polled vehicle's VIN ([7954504](https://github.com/YavorAtanasov/ioniq5-monitor/commit/795450489dd5697f1c27de3385583a975f72c01b))
* timestamp status points with the car's report time ([92fe57e](https://github.com/YavorAtanasov/ioniq5-monitor/commit/92fe57e4d635bbe421a2fc50c4e3fd613fc8fdc3))
* wait for InfluxDB to be healthy before starting dependents ([c65a016](https://github.com/YavorAtanasov/ioniq5-monitor/commit/c65a016032d71c0eebb3c3d7c6391515df55a9fd))
* write lifetime energy counters ([bf017a1](https://github.com/YavorAtanasov/ioniq5-monitor/commit/bf017a15e9f606ce700253539e7218e45f9dde3b))

## [0.1.0](https://github.com/YavorAtanasov/ioniq5-monitor/compare/v0.0.5...v0.1.0) (2026-12-14)


### Features

* add semantic versioning with release-please ([a14d1b0](https://github.com/YavorAtanasov/ioniq5-monitor/commit/a14d1b007600e70a88a26aaadb140c3ba4aa5383))
* add semantic versioning with release-please ([bea9bb8](https://github.com/YavorAtanasov/ioniq5-monitor/commit/bea9bb8d147f7ab5bb3c93c46d061582a8290563))

## Changelog

All notable changes to this project are documented here. This file is
generated by [release-please](https://github.com/googleapis/release-please)
from [Conventional Commit](https://www.conventionalcommits.org/) messages.

Releases v0.0.1–v0.0.5 predate this changelog; see
[GitHub Releases](https://github.com/YavorAtanasov/ioniq5-monitor/releases) for those.
