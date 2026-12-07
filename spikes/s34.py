import relate, json
c=relate.connect(":memory:")
c.execute("""UNWIND $s AS s CREATE (:Symbol {id:s, seq:0})""",{"s":["a","b","c","d","e"]})
c.execute("""UNWIND $e AS e MATCH (x:Symbol {id:e[0]}),(y:Symbol {id:e[1]}) CREATE (x)-[:CALLS]->(y)""",{"e":[["a","b"],["b","c"],["c","d"],["e","b"]]})
def q(s,p=None):
    try:
        r=c.execute(s,p or {}); rows=[x.data() for x in r.fetchall()] if hasattr(r,'fetchall') else list(r); print("OK ",s.split("\n")[0][:70],"->",rows[:6])
    except Exception as ex: print("ERR",s.split("\n")[0][:70],"->",str(ex)[:200])
# S4 variants
q("MATCH (s:Symbol {id:'c'})-[:CALLS]-{1,3}(n:Symbol) RETURN DISTINCT n.id AS id ORDER BY id")
q("MATCH (s:Symbol {id:'c'})-[:CALLS*1..3]-(n:Symbol) RETURN DISTINCT n.id AS id ORDER BY id")
q("MATCH (s:Symbol {id:'c'}) MATCH p = (s)(()-[:CALLS]-()){1,3}(n:Symbol) RETURN DISTINCT n.id AS id ORDER BY id")
q("MATCH p = ANY SHORTEST (s:Symbol {id:'a'})-[:CALLS]->+(n:Symbol {id:'d'}) RETURN length(p) AS l, [x IN nodes(p)|x.id] AS ids")
q("MATCH p = shortestPath((s:Symbol {id:'a'})-[:CALLS*]-(n:Symbol {id:'e'})) RETURN length(p) AS l")
q("EXPLAIN MATCH (s:Symbol {id:'c'})-[:CALLS]-{1,3}(n:Symbol) RETURN DISTINCT n.id")
# S3
import math
def v(i,d=8): 
    x=[0.0]*d; x[i%d]=1.0; return x
c.execute("UNWIND $r AS r CREATE (:Inc {id:r.id, kind:r.k, embedding: vector(r.e, 8, FLOAT32)})",{"r":[{"id":f"i{i}","k":"even" if i%2==0 else "odd","e":v(i)} for i in range(6)]})
c.execute("CREATE (:Fix {id:'f'})")
c.execute("MATCH (i:Inc {id:'i2'}),(f:Fix) CREATE (i)-[:FIXED_BY]->(f)")
q("CREATE VECTOR INDEX inc_emb IF NOT EXISTS FOR (i:Inc) ON (i.embedding) WITH [i.kind] OPTIONS {indexConfig: {`vector.dimensions`: 8, `vector.similarity_function`: 'cosine'}}")
q("MATCH (i:Inc) SEARCH i IN (VECTOR INDEX inc_emb FOR $q WHERE i.kind='even' LIMIT 2) SCORE AS score OPTIONAL MATCH (i)-[:FIXED_BY]->(f) RETURN i.id AS id, round(score,3) AS s, f.id AS fix ORDER BY s DESC",{"q":v(2)})
# list-valued param stored directly (no vector()) + stack_embedding as list
q("CREATE (:T {id:'t', e:$e})",{"e":v(1)})
q("MATCH (t:T) WITH t.e AS e MATCH (i:Inc) SEARCH i IN (VECTOR INDEX inc_emb FOR e LIMIT 2) SCORE AS sc RETURN i.id, sc")
q("MATCH (t:T) MATCH (i:Inc) SEARCH i IN (VECTOR INDEX inc_emb FOR t.e LIMIT 2) SCORE AS sc RETURN i.id, sc")
q("CREATE INDEX FOR (s:Symbol) ON (s.id)")
q("CREATE CONSTRAINT sym_id IF NOT EXISTS FOR (s:Symbol) REQUIRE s.id IS UNIQUE")
q("SHOW INDEXES YIELD name, type RETURN name, type")
