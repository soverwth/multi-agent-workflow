from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

def fahrenheit(c):
    return c * 9 / 5 + 32

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        number = float(parse_qs(urlparse(self.path).query)["v"][0])
        result = fahrenheit(number)
        self.send_response(200)
        self.end_headers()
        self.wfile.write(format(result, "g").encode())

HTTPServer(("127.0.0.1",8090), Handler).serve_forever()
