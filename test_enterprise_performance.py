import tempfile,unittest
from pathlib import Path
import core,tasks
class TaskCandidatePerformanceTest(unittest.TestCase):
 def test_employee_candidates_are_one_scoped_query_for_large_workforce(self):
  with tempfile.TemporaryDirectory() as tmp:
   path=Path(tmp)/'db';core.bootstrap(path,'admin','synthetic-password')
   with core.connect(path) as c:
    a=c.execute('SELECT * FROM users').fetchone()
    c.executemany('INSERT INTO employees(org,number,name,department,base) VALUES (?,?,?,?,?)',[(a['org'],str(i),'Synthetic '+str(i),'D',100) for i in range(5000)])
    uid=core.add_user(c,a,{'username':'employee','role':'employee','employee':1,'password':'synthetic-password'});u=c.execute('SELECT * FROM users WHERE id=?',(uid,)).fetchone()
    class Count:
     count=0
     def execute(self,*args):self.count+=1;return c.execute(*args)
    proxy=Count();state=tasks.snapshot(proxy,u);self.assertEqual(state['task_candidates'],[]);self.assertLessEqual(proxy.count,5)
