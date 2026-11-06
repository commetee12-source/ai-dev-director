import http.client
import threading

import pytest

from dashboard_server import DashboardAlreadyRunning, DashboardServer
from companion_server import CompanionHandler


def test_restart_after_serving_http_preserves_single_instance():
    server = DashboardServer(("127.0.0.1", 0), CompanionHandler)
    address = server.server_address
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with pytest.raises(DashboardAlreadyRunning):
            DashboardServer(address, CompanionHandler)
        connection = http.client.HTTPConnection(*address, timeout=3)
        connection.request("GET", "/")
        response = connection.getresponse()
        assert response.status == 200
        response.read()
        connection.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
    restarted = DashboardServer(address, CompanionHandler)
    restarted.server_close()
