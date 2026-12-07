import relate, time, sys
c=relate.connect("s6dir")
c.execute("UNWIND range(1,5) AS i CREATE (:N {id:i})")
print("ready", flush=True)
time.sleep(3)
c.execute("CREATE (:N {id:99})")
print("wrote", flush=True)
time.sleep(4)
c.close()
