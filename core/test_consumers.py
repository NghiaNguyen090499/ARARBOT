from asgiref.sync import async_to_sync
from channels.testing import WebsocketCommunicator
from django.test import SimpleTestCase

from chatdash.asgi import application


class DashboardConsumerTests(SimpleTestCase):
    def test_anonymous_handshake_closes_without_disconnect_error(self):
        async def scenario():
            communicator = WebsocketCommunicator(application, "/ws/dashboard/")
            connected, _close_code = await communicator.connect()

            self.assertFalse(connected)
            await communicator.wait(timeout=1)

        async_to_sync(scenario)()
