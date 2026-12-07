import http.client
import threading

from blackbox.viewer_server import TYPES, make_server

PATHS = [("/viewer/app.js", "javascript"), ("/viewer/vendor/relate-wasm/relate_bg.wasm", "application/wasm"),
         ("/viewer/vendor/cytoscape/cytoscape.esm.min.js", "javascript"), ("/stores/demo-flight.graph.json", "json"),
         ("/viewer/", "text/html"), ("/", "text/html")]


def test_viewer_server_forces_module_and_wasm_mime_types():
    httpd = make_server(0)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        for path, expected in PATHS:
            conn = http.client.HTTPConnection("127.0.0.1", port)
            conn.request("GET", path)
            resp = conn.getresponse()
            resp.read()
            assert resp.status == 200, path
            assert expected in resp.getheader("Content-Type"), (path, resp.getheader("Content-Type"))
            conn.close()
    finally:
        httpd.shutdown()
        httpd.server_close()
    assert TYPES[".wasm"] == "application/wasm"
