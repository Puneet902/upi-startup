"""JetStream publisher against a real NATS server: `DU_TEST_NATS_URL` or a Testcontainers
`nats:2.10`."""

import os
from collections.abc import AsyncIterator, Iterator

import nats
import pytest
from nats.js.api import StreamConfig

from directupi_common.outbox import JetStreamPublisher

from .conftest import unavailable

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def nats_url() -> Iterator[str]:
    url = os.environ.get("DU_TEST_NATS_URL")
    if url:
        yield url
        return
    try:
        from testcontainers.core.container import DockerContainer
        from testcontainers.core.waiting_utils import wait_for_logs

        container = DockerContainer("nats:2.10-alpine").with_command("-js").with_exposed_ports(4222)
        container.start()
        wait_for_logs(container, "Server is ready", timeout=30)
    except Exception as exc:
        unavailable(f"no DU_TEST_NATS_URL and Docker/Testcontainers failed: {type(exc).__name__}")
        return
    try:
        yield f"nats://{container.get_container_host_ip()}:{container.get_exposed_port(4222)}"
    finally:
        container.stop()


@pytest.fixture
async def js(nats_url: str) -> AsyncIterator[nats.js.JetStreamContext]:
    nc = await nats.connect(nats_url)
    jsc = nc.jetstream()
    await jsc.add_stream(StreamConfig(name="DUTEST", subjects=["test.>"]))
    try:
        yield jsc
    finally:
        await jsc.delete_stream("DUTEST")
        await nc.close()


async def test_duplicate_msg_id_is_deduplicated(js: nats.js.JetStreamContext) -> None:
    pub = JetStreamPublisher(js)
    await pub.publish("test.order.created", b'{"n":1}', msg_id="evt_01JDQ8Z3V2X4M5N6P7Q8R9S0T1")
    await pub.publish("test.order.created", b'{"n":1}', msg_id="evt_01JDQ8Z3V2X4M5N6P7Q8R9S0T1")
    await pub.publish("test.order.created", b'{"n":2}', msg_id="evt_01JDQ8Z3V2X4M5N6P7Q8R9S0T2")
    info = await js.stream_info("DUTEST")
    assert info.state.messages == 2


async def test_publish_to_unbound_subject_raises(js: nats.js.JetStreamContext) -> None:
    pub = JetStreamPublisher(js, timeout=1.0)
    with pytest.raises(Exception):  # noqa: B017 - any failure must surface so the relay retries
        await pub.publish("nowhere.order.created", b"{}", msg_id="evt_01JDQ8Z3V2X4M5N6P7Q8R9S0T3")
