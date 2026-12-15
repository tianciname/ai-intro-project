import subprocess,sys,json,os,tempfile,pathlib
with tempfile.TemporaryDirectory() as d:
    def run(*calls):
        rows=[("initialize",{"protocolVersion":"2025-11-25"}),("tools/list",{})]+[("tools/call",dict(name=n,arguments=a)) for n,a in calls]
        data="".join(json.dumps(dict(jsonrpc="2.0",id=i,method=m,params=p))+"\n" for i,(m,p) in enumerate(rows))
        out=subprocess.check_output([sys.executable,"-X","utf8",str(pathlib.Path(__file__).with_name("court.py"))],input=data.encode(),env=dict(os.environ,COURT_DB=d+"/test.db"))
        r=[json.loads(x)["result"] for x in out.splitlines()]
        assert r[0]["serverInfo"]["name"]=="court" and len(r[1]["tools"])==6
        return [None if x["isError"] else json.loads(x["content"][0]["text"]) for x in r[2:]]
    a=("analyze_case",dict(case_id=1,exclude_ids=[]))
    r=run(("create_case",dict(title="测试")),("add_claim",dict(case_id=1,side="原告",issue="用途",claim="借款")),("add_evidence",dict(case_id=1,source="聊天第1页",excerpt="借款")),("link_evidence",dict(case_id=1,claim_id=1,evidence_id=1,relation="支持",reason="提及借款")),("analyze_case",dict(case_id=1,exclude_ids=[1])))
    assert all(r) and r[-1]["争议"]["用途"]["原告"][0]["排除后失去全部支持"]
    r=run(a,("list_cases",{}),("analyze_case",dict(case_id=1,exclude_ids=[9])))
    assert r[0]["争议"]["用途"]["原告"][0]["支持"] and len(r[1])==1 and r[2] is None
    print("PASS")
