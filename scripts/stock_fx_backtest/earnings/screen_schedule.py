"""Install/remove the whole-market screen (13:00) and its price job (15:30), each on
its own. The 10:30 job is untouched, and installing one does not touch the other."""
import argparse
import json
import os
import shutil
import subprocess
from pathlib import Path

from .model import private_path
from .schedule import deploy,register

LABEL='com.jarvis.earnings-screen'
HOUR,MINUTE=13,0
PRICE_LABEL='com.jarvis.earnings-prices'
PRICE_HOUR,PRICE_MINUTE=15,30


def make_plist(python,runtime,root,universe,reports,secrets_file):
    return dict(Label=LABEL,ProgramArguments=[str(python),'-m','stock_fx_backtest.earnings.screen','run','--root',str(root),'--universe',str(universe),
                '--reports',str(reports),'--secrets-file',str(secrets_file)],WorkingDirectory=str(runtime),StartCalendarInterval=dict(Hour=HOUR,Minute=MINUTE),
                RunAtLoad=False,ProcessType='Background',LowPriorityIO=True,EnvironmentVariables=dict(PYTHONUNBUFFERED='1',TZ='Asia/Tokyo'),
                StandardOutPath=str(root/'screen-launchd.log'),StandardErrorPath=str(root/'screen-launchd-error.log'),Umask=0o077)


def make_price_plist(python,runtime,root,universe,secrets_file):
    return dict(Label=PRICE_LABEL,ProgramArguments=[str(python),'-m','stock_fx_backtest.earnings.screen_prices','run','--root',str(root),'--universe',str(universe),
                '--secrets-file',str(secrets_file)],WorkingDirectory=str(runtime),StartCalendarInterval=dict(Hour=PRICE_HOUR,Minute=PRICE_MINUTE),
                RunAtLoad=False,ProcessType='Background',LowPriorityIO=True,EnvironmentVariables=dict(PYTHONUNBUFFERED='1',TZ='Asia/Tokyo'),
                StandardOutPath=str(root/'prices-launchd.log'),StandardErrorPath=str(root/'prices-launchd-error.log'),Umask=0o077)


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('action',choices=('install','remove'));ap.add_argument('--job',choices=('screen','prices'),default='screen')
    ap.add_argument('--root',default=str(Path.home()/'.jarvis_state/earnings_db'));ap.add_argument('--python');ap.add_argument('--universe')
    ap.add_argument('--reports',default=str(Path.home()/'.jarvis_reports/earnings_db/screen'));ap.add_argument('--secrets-file',default=str(Path.home()/'git-repos/.env.jarvis_private'))
    args=ap.parse_args();root=private_path(args.root);label=PRICE_LABEL if args.job=='prices' else LABEL
    if args.action=='remove':
        result=subprocess.run(['launchctl','bootout',f'gui/{os.getuid()}/{label}'],capture_output=True);agent=Path.home()/'Library/LaunchAgents'/(label+'.plist')
        if agent.exists():
            archived=root/'runtime/disabled-plists'/agent.name;archived.parent.mkdir(parents=True,exist_ok=True,mode=0o700);shutil.move(str(agent),str(archived))
        print(json.dumps(dict(label=label,bootout_exit=result.returncode,retained_files=True)));return 0
    if not args.python or not args.universe:ap.error('install requires --python and --universe')
    resolve=lambda p:Path(p).expanduser().resolve();runtime=deploy(root)
    if args.job=='prices':
        agent=register(label,make_price_plist(Path(args.python).expanduser().absolute(),runtime,root,resolve(args.universe),resolve(args.secrets_file)),root)
        print(json.dumps(dict(label=label,plist=str(agent),runtime=str(runtime),schedule=f'{PRICE_HOUR:02}:{PRICE_MINUTE:02} local')));return 0
    # The venv's python symlink must not be resolved: that would lose its packages.
    agent=register(LABEL,make_plist(Path(args.python).expanduser().absolute(),runtime,root,resolve(args.universe),resolve(args.reports),resolve(args.secrets_file)),root)
    print(json.dumps(dict(label=LABEL,plist=str(agent),runtime=str(runtime),schedule=f'{HOUR:02}:{MINUTE:02} local')));return 0


if __name__=='__main__':raise SystemExit(main())
