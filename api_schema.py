"""OpenAPI catalogue generated from the actual dispatch, not invented adapters."""
import ast
from pathlib import Path
import core

def spec(c,u,d=None):
    core.require(u,'admin')
    import server
    routes=server.MUTATION_ROUTES
    paths={}
    for path,fn in routes.items():
        paths[path]={'post':{'operationId':fn.__module__+'_'+fn.__name__+'_'+path.rsplit('/',1)[-1],'summary':fn.__module__+'.'+fn.__name__,'description':'Existing domain validation and tenant/role checks apply; request fields are documented in source and operation guide.','security':[{'session':[],'csrf':[]}],'requestBody':{'required':True,'content':{'application/json':{'schema':{'type':'object'}}}},'responses':{'200':{'description':'Domain result'},'400':{'description':'Validation or domain rejection'},'401':{'description':'Authentication required'},'403':{'description':'Access or CSRF denied'},'503':{'description':'Unavailable'}}}}
    paths['/api/ui/export']={'post':{'summary':'Scoped workbook export; at most5000 records','security':[{'session':[],'csrf':[]}],'requestBody':{'required':True,'content':{'application/json':{'schema':{'type':'object','required':['resource'],'properties':{'resource':{'enum':['employees','attendance','contracts','leave','payroll']},'columns':{'type':'array','items':{'type':'string'}},'search':{'type':'string','maxLength':120},'start':{'type':'string','format':'date'},'end':{'type':'string','format':'date'}}}}}},'responses':{'200':{'description':'Authorized XLSX workbook','content':{'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet':{'schema':{'type':'string','format':'binary'}}}},'400':{'description':'Invalid scope/projection/filter/record limit'},'401':{'description':'Authentication required'},'403':{'description':'Permission or CSRF denied'}}}}
    paths['/api/state']={'get':{'deprecated':True,'description':'Legacy full role-scoped state; prefer section endpoints.','security':[{'session':[]}],'responses':{'200':{'description':'Role-scoped application state'},'401':{'description':'Authentication required'}}}}
    for section in ('bootstrap',)+core.STATE_SECTIONS:
        paths['/api/state/'+section]={'get':{'summary':'Role-scoped state section: '+section,'security':[{'session':[]}],'responses':{'200':{'description':'Section projection only'},'401':{'description':'Authentication required'},'403':{'description':'MFA enrolment required for sensitive roles'}}}}
    paths['/api/webhooks/{client}']={'post':{'description':'HMAC-SHA256 over timestamp.event_id.exact_body; five-minute window; tenant-bound idempotency. Accepted events remain quarantined.','parameters':[{'name':n,'in':'header','required':True,'schema':{'type':'string'}} for n in ('Idempotency-Key','X-Madar-Timestamp','X-Madar-Signature')]+[{'name':'client','in':'path','required':True,'schema':{'type':'string'}}],'responses':{'202':{'description':'Accepted or identical duplicate'},'400':{'description':'Invalid signature, scope, payload or conflicting duplicate'}}}}
    return {'openapi':'3.1.0','info':{'title':'MADAR HR','version':'RC56-candidate','description':'Internal domain API. No official government or bank connector is asserted.'},'paths':paths,'components':{'securitySchemes':{'session':{'type':'apiKey','in':'cookie','name':'sid'},'csrf':{'type':'apiKey','in':'header','name':'X-CSRF-Token'}}}}
