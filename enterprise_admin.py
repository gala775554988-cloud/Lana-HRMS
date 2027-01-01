"""Explicit operator controls; no secret values accepted on the command line."""
import argparse,os
import core,data_crypto,sso,enterprise_security
p=argparse.ArgumentParser();p.add_argument('operation',choices=['initialize','rotate-data','verify-audit','link-identity']);p.add_argument('--org',type=int);p.add_argument('--username');p.add_argument('--provider');p.add_argument('--subject');a=p.parse_args();url=os.environ.get('DATABASE_URL') or os.environ['MADAR_DB']
if a.operation=='initialize':core.initialize(url);print('Schema initialized')
else:
 with core.connect(url) as c:
  core.set_context(c,system=True);c.execute('BEGIN IMMEDIATE')
  if a.operation=='rotate-data':print('Rewrapped attachments:',data_crypto.rotate(c))
  elif a.operation=='verify-audit':print(enterprise_security.verify_audit(c,a.org))
  elif a.operation=='link-identity':
   config=sso.config().get(a.provider);u=c.execute('SELECT * FROM users WHERE org=? AND username=?',(a.org,a.username)).fetchone()
   if not config or config['org']!=a.org or not u or not a.subject or len(a.subject)>255:raise core.Error('هوية أو مستخدم أو منشأة غير متوافقة')
   c.execute('INSERT INTO sso_identities VALUES (?,?,?,?)',(a.org,a.provider,a.subject,u['id']));core.audit(c,u,'security.sso_identity_linked',{'provider':a.provider})
   print('Existing identity linked; no role was granted')
