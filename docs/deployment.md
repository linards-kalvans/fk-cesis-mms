# Deployment Ownership — fk-cesis-mms

Deployment runtime ownership has moved to `https://github.com/linards-kalvans/fk-cesis`.

MMS owns application source, the Dockerfile, image build and publication, version policy, application checks and local smoke tests. The infrastructure maintainer owns deployed Compose, host configuration, release controls and operational coordination. Confirm actual edge ownership and backup coverage with the operator.

## References

- The [runtime contract](runtime-contract.md) at `docs/runtime-contract.md` defines application requirements.
- [Local Docker smoke](local-docker-smoke.md) at `docs/local-docker-smoke.md` covers local verification.
- Use the infrastructure [deployment guide](https://github.com/linards-kalvans/fk-cesis/blob/3bc2f4f3858fca230daba6eca7b2ec9a39fbc8aa/docs/fk-cesis-mms-deployment.md), [native production record](https://github.com/linards-kalvans/fk-cesis/blob/3bc2f4f3858fca230daba6eca7b2ec9a39fbc8aa/docs/native-billing-cutover.md) and [existing DEV ledger guide](https://github.com/linards-kalvans/fk-cesis/blob/3bc2f4f3858fca230daba6eca7b2ec9a39fbc8aa/docs/w2-dev-operations.md#refresh-an-existing-local-ledger) at the reviewed revision. Recheck the target revision before use.
- [Release evidence](acceptance/m0-architecture-review.md) records the source revisions and limitations. [W2 readiness](w2-readiness.md#first-live-cycle-gates) owns activation gates.

## Image contract

`ghcr.io/linards-kalvans/fk-cesis-mms` publishes floating `dev` and `main` tags and versioned `<major>.<minor>` tags. Use the accepted digest for both deployed application processes in the reviewed local and native profiles. The operator must assess migration and recovery compatibility before rollback.
