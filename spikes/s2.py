import relate, time, os, shutil, json
p="spikes/s2.rl"
for x in (p,): 
    if os.path.isdir(x): shutil.rmtree(x)
    elif os.path.exists(x): os.remove(x)
c=relate.connect(p)
t=time.time()
nodes=[{"id":f"n{i}","k":i%7} for i in range(1000)]
c.execute("UNWIND $r AS r CREATE (:Sym {id:r.id,k:r.k})",{"r":nodes})
rels=[{"a":f"n{i%1000}","b":f"n{(i*7+1)%1000}"} for i in range(3000)]
c.execute("UNWIND $r AS r MATCH (a:Sym {id:r.a}),(b:Sym {id:r.b}) CREATE (a)-[:CALLS {seq:0}]->(b)",{"r":rels})
print("insert s",time.time()-t)
c.close()
print(os.path.isdir(p), os.path.isfile(p))
c=relate.connect(p)
print(c.execute("MATCH (n:Sym) RETURN count(n) AS n").single()["n"], c.execute("MATCH ()-[r:CALLS]->() RETURN count(r) AS n").single()["n"])
# transactions
c.autocommit=False
c.execute("CREATE (:Sym {id:'tx1'})"); c.rollback()
print("after rollback", c.execute("MATCH (n:Sym {id:'tx1'}) RETURN count(n) AS n").single()["n"])
c.execute("CREATE (:Sym {id:'tx2'})"); c.commit()
print("after commit", c.execute("MATCH (n:Sym {id:'tx2'}) RETURN count(n) AS n").single()["n"])
c.autocommit=True
# lock
try:
    c2=relate.connect(p); print("second opener OK?!")
except Exception as e: print("second opener:",type(e).__name__,str(e)[:150])
c.close()
