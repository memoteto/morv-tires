"""Replay nine price edits in current and proposed Qt views without saving documents."""
import sys, tempfile, json, time
from pathlib import Path
from contextlib import closing
sys.path.insert(0,str(Path.cwd()/'design/rfq-ux-review'))
import prototype as p
from PySide6.QtCore import QEvent, QObject
class Counter(QObject):
 def __init__(self): super().__init__();self.n=0
 def eventFilter(self,o,e):
  if e.type() in (QEvent.Type.MouseButtonPress,QEvent.Type.MouseButtonDblClick): self.n+=1
  return False
app=p.QApplication([]);p.workers.SYNC=True;t=p.theme.apply(app,dark=False)
c=Counter();app.installEventFilter(c)
result={}
with tempfile.TemporaryDirectory() as d:
 with closing(p.open_db(Path(d)/'fake.db',create=True)) as con:
  session,req,quotes=p.seed(con);data=p.rfq_awards.load_inputs(con,session.user,req.request_id)
  before='\n'.join(con.iterdump());c.n=0;start=time.monotonic()
  for quote in quotes:
   w=p.QuoteDialog(session,req.request_id,quote.revision_id);w.show();p._settle(app)
   for row in range(3):
    idx=w.model.index(row,0) if hasattr(w,'model') else w.line_table.model().index(row,0)
    w.line_table.scrollTo(idx);p._settle(app)
    point=w.line_table.visualRect(idx).center()
    p.QTest.mouseClick(w.line_table.viewport(),p.Qt.MouseButton.LeftButton,pos=point)
    p.QTest.mouseDClick(w.line_table.viewport(),p.Qt.MouseButton.LeftButton,pos=point)
    p._settle(app)
    assert w.editing==row,(w.editing,row)
    p.QTest.mouseClick(w.price,p.Qt.MouseButton.LeftButton)
    p.QTest.keyClick(w.price,p.Qt.Key.Key_A,p.Qt.KeyboardModifier.ControlModifier)
    p.QTest.keyClicks(w.price,'211.00');p.QTest.keyClick(w.price,p.Qt.Key.Key_Return);p._settle(app)
    assert w.lines[row].unit_price==21100
   p.dispose(w,app)
  result['current']={'pointer_events':c.n,'dialogs':3,'elapsed_ms':round((time.monotonic()-start)*1000)}
  c.n=0;start=time.monotonic();w=p.Workspace(data,t,session);w.show();p._settle(app)
  for col in range(3,6):
   idx=w.model.index(0,col);w.view.scrollTo(idx);p._settle(app)
   point=w.view.visualRect(idx).topLeft()+p.QPoint(35,12)
   p.QTest.mouseClick(w.view.viewport(),p.Qt.MouseButton.LeftButton,pos=point)
   p.QTest.mouseDClick(w.view.viewport(),p.Qt.MouseButton.LeftButton,pos=point)
   p._settle(app)
   for row in range(3):
    editor=next(e for e in w.view.findChildren(p.QLineEdit) if e.isVisible())
    p.QTest.keyClick(editor,p.Qt.Key.Key_A,p.Qt.KeyboardModifier.ControlModifier)
    p.QTest.keyClicks(editor,'211.00');p.QTest.keyClick(editor,p.Qt.Key.Key_Return);p._settle(app)
    assert w.model.values(row,col)[0]==21100
   p.QTest.keyClick(next(e for e in w.view.findChildren(p.QLineEdit) if e.isVisible()),p.Qt.Key.Key_Escape)
  result['improved']={'pointer_events':c.n,'dialogs':1,'elapsed_ms':round((time.monotonic()-start)*1000)}
  p.dispose(w,app);assert '\n'.join(con.iterdump())==before
print(json.dumps(result,indent=2))
