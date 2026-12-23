import sys, json, uuid
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from backend.repair_job import ROOT, OpenAICompatibleClient, execute, write, snapshot, version

REPAIR_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "repair"
root=ROOT.parent/"repair-validation"
project=root/("java-"+uuid.uuid4().hex[:8])
src="""import com.sun.net.httpserver.HttpServer;
import java.net.InetSocketAddress;
public class Main {
    static int square(int n) { return n + n; }
    public static void main(String[] args) throws Exception {
        HttpServer server=HttpServer.create(new InetSocketAddress("127.0.0.1",8056),0);
        server.createContext("/", x -> {
            int n=Integer.parseInt(x.getRequestURI().getQuery());
            byte[] data=Integer.toString(square(n)).getBytes();
            x.sendResponseHeaders(200,data.length);
            x.getResponseBody().write(data);
            x.close();
        });
        server.start();
    }
}
"""
test="""import java.net.URI;
public class Test {
    public static void main(String[] args) throws Exception {
        for (String arg : args) {
            int n=Integer.parseInt(arg);
            try (var in=URI.create("http://127.0.0.1:8056/?"+arg).toURL().openStream()) {
                int actual=Integer.parseInt(new String(in.readAllBytes()));
                System.out.println(actual);
                if (actual!=n*n) throw new AssertionError("square("+n+") expected "+n*n+" actual "+actual);
            }
        }
    }
}
"""
write(project,{"Main.java":src.encode(),"Test.java":test.encode()})
profile=dict(project=project.name,image=(REPAIR_FIXTURES/"jdk.txt").read_text().strip(),editable=["Main.java"],
             test=["java","Test","-3","0","4"],health=["java","Test","2"],accept=["java","Test","7"],expected="49",allow_auto_source=True)
cfg=project.with_suffix(".json")
cfg.write_text(json.dumps(profile))
client=OpenAICompatibleClient()
calls=[]
client.set_model_call_recorder(calls.append)
job=execute(cfg,allow_model=True,model_client=client)
(ROOT/job["id"]/"model_calls.json").write_text(json.dumps(calls,indent=2))
print(job["id"],job["status"],job["events"][-1]["log"])
assert calls and job["status"]=="PASSED" and job["round"]>0
assert any(e["stage"]=="test" and e["code"]==1 for e in job["events"])
assert any(e["stage"]=="regression" and e["code"]==0 for e in job["events"])
assert version(snapshot(project))==job["version"]
