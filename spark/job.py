"""Spark 컨테이너 안에서 실행한다. Parquet를 읽어 질문마다 RUNS번 재고 결과를 JSON 한 줄로 출력한다."""

import json
import os
import time

from pyspark.sql import SparkSession
from queries import QUERIES, RUNS

started = time.perf_counter()
spark = (
    SparkSession.builder.appName("kbo-db")
    .config("spark.ui.enabled", "false")
    .config("spark.sql.shuffle.partitions", str(os.cpu_count()))
    .getOrCreate()
)
spark.sparkContext.setLogLevel("ERROR")
spark.read.parquet("/data/pitches.parquet").createOrReplaceTempView("pitches")
out = {
    "start": time.perf_counter() - started,
    "cores": spark.sparkContext.defaultParallelism,
    "version": spark.version,
    "queries": {},
}
for name, query in QUERIES.items():
    seconds = []
    for _ in range(RUNS + 1):
        began = time.perf_counter()
        rows = [list(r) for r in spark.sql(query).collect()]
        seconds.append(time.perf_counter() - began)
    out["queries"][name] = {"first": seconds[0], "seconds": seconds[1:], "rows": rows}
print("RESULT " + json.dumps(out, default=float))
