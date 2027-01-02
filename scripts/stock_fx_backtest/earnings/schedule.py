"""Install/remove the approved local 10:30 job with a versioned code-only runtime."""
import argparse
import json
import os
import plistlib
import shutil
import subprocess
from pathlib import Path

from .model import digest,private_path,write_private

LABEL="com.jarvis.earnings-db-daily"


def make_plist(python,runtime,root,universe,config,reports,secrets_file):
    return dict(Label=LABEL,ProgramArguments=[str(python),"-m","stock_fx_backtest.earnings.daily",
                "--root",str(root),"--universe",str(universe),"--config",str(config),
                "--reports",str(reports),"--secrets-file",str(secrets_file)],
                WorkingDirectory=str(runtime),StartCalendarInterval=dict(Hour=10,Minute=30),RunAtLoad=False,
                ProcessType="Background",EnvironmentVariables=dict(PYTHONUNBUFFERED="1",TZ="Asia/Tokyo"),
                StandardOutPath=str(root/"daily-launchd.log"),StandardErrorPath=str(root/"daily-launchd-error.log"),
                Umask=0o077)


def deploy(root):
    """Copy the code into a content-addressed release; installed jobs keep theirs."""
    package=Path(__file__).resolve().parents[1]
    files=[package/name for name in ("__init__.py","scorecard.py","paper_ledger.py","costs.py")]+sorted((package/"earnings").glob("*.py"))+[package/"earnings"/name for name in ("screen_weights.json","screen_trial.json")]
    version=digest([(p.relative_to(package).as_posix(),digest(p.read_bytes())) for p in files])[:20]
    runtime=root/"runtime/releases"/version
    for p in files:
        target=runtime/"stock_fx_backtest"/p.relative_to(package)
        if not target.exists():
            target.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
            shutil.copyfile(p,target)
            target.chmod(0o600)
    return runtime


def register(label,data,root):
    agent=Path.home()/"Library/LaunchAgents"/(label+".plist")
    agent.parent.mkdir(parents=True,exist_ok=True)
    if agent.exists():
        existing=plistlib.loads(agent.read_bytes())
        write_private(root/"runtime"/("previous-"+digest(existing)+".json"),existing)
        subprocess.run(["launchctl","bootout",f"gui/{os.getuid()}/{label}"],capture_output=True)
    agent.write_bytes(plistlib.dumps(data))
    agent.chmod(0o600)
    result=subprocess.run(["launchctl","bootstrap",f"gui/{os.getuid()}",str(agent)],capture_output=True,text=True)
    if result.returncode:
        raise RuntimeError("launchctl bootstrap failed")
    return agent


def install(python,root,universe,config,reports,secrets_file):
    root=private_path(root)
    runtime=deploy(root)
    # Resolving a venv's python symlink would bypass its site-packages.
    data=make_plist(Path(python).expanduser().absolute(),runtime,root,Path(universe).expanduser().resolve(),
                    Path(config).expanduser().resolve(),Path(reports).expanduser().resolve(),Path(secrets_file).expanduser().resolve())
    agent=register(LABEL,data,root)
    return dict(label=LABEL,plist=str(agent),runtime=str(runtime),schedule="10:30 system local time (Mac timezone must be Asia/Tokyo)")


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("action",choices=("install","remove"))
    ap.add_argument("--root",default=str(Path.home()/".jarvis_state/earnings_db"))
    ap.add_argument("--python")
    ap.add_argument("--universe")
    ap.add_argument("--config")
    ap.add_argument("--reports",default=str(Path.home()/".jarvis_reports/earnings_db/daily"))
    ap.add_argument("--secrets-file",default=str(Path.home()/"git-repos/.env.jarvis_private"))
    args=ap.parse_args()
    if args.action=="remove":
        result=subprocess.run(["launchctl","bootout",f"gui/{os.getuid()}/{LABEL}"],capture_output=True)
        agent=Path.home()/"Library/LaunchAgents"/(LABEL+".plist")
        if agent.exists():
            archived=private_path(args.root)/"runtime/disabled-plists"/(LABEL+".plist")
            archived.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
            shutil.move(str(agent),str(archived))
        print(json.dumps(dict(label=LABEL,bootout_exit=result.returncode,retained_files=True)))
        return 0 if result.returncode==0 else 1
    if not args.python or not args.universe or not args.config:
        ap.error("install requires --python, --universe, --config")
    print(json.dumps(install(args.python,args.root,args.universe,args.config,args.reports,args.secrets_file),ensure_ascii=False))
    return 0


if __name__=="__main__":
    raise SystemExit(main())
