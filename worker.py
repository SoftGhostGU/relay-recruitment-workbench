"""Optional outbox consumer. Run one or more workers against the same database."""
import os,time
from urllib.parse import urlsplit
import httpx
from app import send_outbox

def main():
    url=os.environ['WEBHOOK_URL']
    if urlsplit(url).scheme!='https':
        raise SystemExit('WEBHOOK_URL must be an approved HTTPS endpoint')
    secret=os.environ['WEBHOOK_SECRET']
    if len(secret)<32:raise SystemExit('Use a suitably long endpoint signing secret')
    with httpx.Client(follow_redirects=False) as client:
        while True:
            worked=send_outbox(url,secret,client)
            if worked is None:time.sleep(1)
if __name__=='__main__':main()
