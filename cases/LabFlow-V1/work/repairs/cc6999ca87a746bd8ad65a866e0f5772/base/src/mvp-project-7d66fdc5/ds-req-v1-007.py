import json, sqlite3, subprocess, threading, time, urllib.error, urllib.request

class Harness:
    def __init__(self, base_url, database):
        self.base, self.db, self.rows = base_url.rstrip('/'), database, []

    def query(self, sql, params=()):
        with sqlite3.connect(self.db) as con:
            con.row_factory = sqlite3.Row
            return [dict(r) for r in con.execute(sql, params).fetchall()]

    def request(self, name, method, path, codes, body=None, token=None, after=()):
        data = None if body is None else json.dumps(body).encode()
        headers = {'Content-Type': 'application/json'}
        if token: headers['Authorization'] = 'Bearer ' + token
        req = urllib.request.Request(self.base + path, data, headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=10) as res:
                status, raw = res.status, res.read()
        except urllib.error.HTTPError as e:
            status, raw = e.code, e.read()
        try: response = json.loads(raw)
        except (ValueError, UnicodeDecodeError): response = raw.decode(errors='replace')
        expected = codes if isinstance(codes, (list, tuple)) else [codes]
        checks = []
        for label, sql, params, wanted in after:
            actual = self.query(sql, params)
            checks.append({'name': label, 'sql': sql, 'expected': wanted,
                           'actual': actual, 'passed': actual == wanted})
        row = {'test': name, 'request': {'method': method, 'path': path, 'body': body},
               'expected_status': expected, 'status': status, 'response': response,
               'persistence': checks,
               'passed': status in expected and all(c['passed'] for c in checks)}
        self.rows.append(row)
        return row

    def concurrent(self, name, method, path, codes, bodies, tokens=None, after=()):
        barrier, lock, out = threading.Barrier(len(bodies)), threading.Lock(), []
        def worker(i):
            barrier.wait()
            token = None if tokens is None else tokens[i]
            row = self.request(name + '-' + str(i), method, path, codes, bodies[i], token, after)
            with lock: out.append(row)
        threads = [threading.Thread(target=worker, args=(i,)) for i in range(len(bodies))]
        for t in threads: t.start()
        for t in threads: t.join()
        return out

    def restart(self, process, command, queries, ready='/health'):
        process.terminate()
        try: process.wait(5)
        except subprocess.TimeoutExpired:
            process.kill(); process.wait()
        new_process = subprocess.Popen(command)
        for _ in range(50):
            try:
                urllib.request.urlopen(self.base + ready, timeout=1).close(); break
            except Exception: time.sleep(.1)
        else: raise RuntimeError('restart readiness failed')
        result = {label: self.query(sql, params) for label, sql, params in queries}
        self.rows.append({'test': 'restart-same-sqlite', 'queries': result,
                          'passed': True, 'process': new_process})
        return result

    def frontend_may_show_success(self, row):
        return 200 <= row['status'] < 300 and row['passed'] and bool(row['persistence'])

    def report(self):
        return {'tests': self.rows, 'all_passed': bool(self.rows) and all(r['passed'] for r in self.rows),
                'release_approved': False}
