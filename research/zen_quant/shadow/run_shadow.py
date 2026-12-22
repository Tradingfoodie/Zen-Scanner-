"""Reproduce offline from frozen source/captures; optionally accepts an old scan log."""
import argparse,hashlib,json,os,sys,tempfile,zipfile,subprocess
from pathlib import Path
P=Path(__file__).resolve().parent
def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--legacy-log",type=Path)
    args=parser.parse_args();out=args.output.resolve();out.mkdir(parents=True,exist_ok=True)
    archive=P/"Zen_Quant_Box_Ladder_V1.zip"
    assert hashlib.sha256(archive.read_bytes()).hexdigest()=="159658e1c289d116b015eed4ddae6c80caab7d0623181808963dafca4ce512a4"
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp); box=root/"box";box.mkdir()
        with zipfile.ZipFile(archive) as z:z.extractall(box)
        with zipfile.ZipFile(box/"baseline/FROZEN_RC.zip") as z:z.extractall(root)
        base=root/"zen_scanner_verified"
        sys.path[:0]=[str(box/"src"),str(box/"adapter"),str(base)]
        from target_first import route_target_first
        from finalize_shadow import run
        from collections import Counter
        import pandas as pd
        evidence=box/"evidence/replay"; captures=box/"captures"
        report=json.loads((evidence/"report.json").read_text())
        result=run(evidence/"report.json",evidence/"daily_archive.json",captures/"ops/2026-12-21/market15",captures/"ops/2026-12-21",evidence/"no_option_captures",captures/"daily/calendar.json",out/"shadow_finalization.json",contract_router=route_target_first)
        summary={"mode":"offline_historical_shadow","session":report["session"],"cutoff":report["cutoff"],"equities_evaluated":len(report["records"]),"states":dict(Counter(v["status"] for v in report["records"])),"approaching":len(report["approaching"]),"target_gate_pass":sum(a["contract"]["target_gate_pass"] for a in result["candidate_audit"]),"provider_calls":sum(a["contract"]["provider_called"] for a in result["candidate_audit"]),"qualified_contracts":len(result["ready"]),"orders":0}
        if args.legacy_log:
            old=pd.read_csv(args.legacy_log,low_memory=False);old=old[old.scan_date.astype(str).str[:10]==report["session"]]
            summary["legacy_same_date_rows_by_style"]={str(k):int(v) for k,v in old.groupby("style").size().items()}
            summary["comparison_limit"]="Different universe, cutoff/provenance and filters; descriptive counts only, not a matched A/B performance comparison."
        (out/"shadow_summary.json").write_text(json.dumps(summary,indent=2)+"\n")
        print(json.dumps(summary,indent=2))
        env=os.environ|{"PYTHONPATH":os.pathsep.join(map(str,[P,box/"src",box/"adapter",base]))}
        subprocess.run([sys.executable,"-m","unittest","-v","test_target_first"],cwd=P,env=env,check=True)
        subprocess.run([sys.executable,"-m","unittest","discover","-s",str(box/"src"),"-p","test_ladder.py","-q"],env=env,check=True)
if __name__=="__main__":main()
