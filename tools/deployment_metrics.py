#!/usr/bin/env python3
"""Measure actual compressed wrapper HTTP, fresh builds, and a paced campus-link model."""

from __future__ import annotations

import statistics
import time
from typing import Any

from deployment_gate import client, csrf, execute, store_results

MEASURE = r"""
import gzip,json,time,threading
from pathlib import Path
import httpx
from mediator.catalog import SourceCatalog,load_registrations
from mediator.record_search import match_vehicles

rate=RATE
clock_lock=threading.Lock()
next_byte=[time.monotonic()]
class Paced(httpx.SyncByteStream):
 def __init__(self,stream): self.stream=stream
 def __iter__(self):
  for chunk in self.stream:
   if rate:
    with clock_lock:
     now=time.monotonic()
     start=max(now,next_byte[0]); next_byte[0]=start+len(chunk)/rate
     deadline=next_byte[0]
    time.sleep(max(0,deadline-now))
   yield chunk
 def close(self): self.stream.close()
class Link(httpx.BaseTransport):
 def __init__(self): self.held=httpx.HTTPTransport()
 def handle_request(self,request):
  response=self.held.handle_request(request)
  if rate: time.sleep(.040)
  response.stream=Paced(response.stream)
  return response
 def close(self): self.held.close()
metrics=[]
def request(req): req.extensions['gate_start']=time.monotonic()
def observe(resp):
 resp.read()
 metrics.append(dict(source=resp.json()['source_id'],encoding=resp.headers.get('content-encoding'),
  vary=resp.headers.get('vary'),wire_bytes=resp.num_bytes_downloaded,decoded_bytes=len(resp.content),
  elapsed_ms=(time.monotonic()-resp.request.extensions['gate_start'])*1000,
  rows=resp.json()['rows_returned'],complete=resp.json()['complete']))
with httpx.Client(transport=Link(),event_hooks={'request':[request],'response':[observe]}) as c:
 root=Path('/opt/setu')
 result=match_vehicles(root,QUERY,catalog=SourceCatalog(load_registrations(root),client=c))
 raw=result.model_dump_json().encode()
 assert len(metrics)==5 and len({m['source'] for m in metrics})==5
 assert all(m['encoding']=='gzip' for m in metrics)
 print(json.dumps(dict(query=QUERY,complete=result.complete,config=result.config,
  total_ms=result.elapsed_ms,sources=metrics,wire_bytes=sum(m['wire_bytes'] for m in metrics),
  decoded_bytes=sum(m['decoded_bytes'] for m in metrics),result_bytes=len(raw),
  result_gzip_level1_bytes=len(gzip.compress(raw,compresslevel=1,mtime=0)),
  candidates=len(result.candidates),record_pool=len(result.record_pool),
  evidence_links=sum(s.total for s in result.record_sets),
  retrieval=[{k:v for k,v in r.model_dump(mode='json').items() if k!='queries'}
             for r in result.retrieval])))
"""


def measure() -> None:
    report: dict[str, Any] = {
        "scope": "local Docker bridge HTTP; independent volumes and stores",
        "physical_wifi_acceptance": "not run",
        "samples_per_case": 3,
        "link_model": "10 Mbit/s aggregate compressed ingress, 40 ms per-source response delay; "
        "stdlib pacing over real HTTP, not a physical campus measurement",
    }
    for label, rate in [("local", 0), ("campus_model", 1_250_000)]:
        rows = []
        for query in ("ZZOABA006O", "ZZ0AAA0001"):
            code = MEASURE.replace("RATE", str(rate)).replace("QUERY", repr(query))
            samples = [execute("main", code) for _ in range(3)]
            rows.append(
                {
                    "query": query,
                    "samples": samples,
                    "median_ms": statistics.median(s["total_ms"] for s in samples),
                }
            )
            print(label, query, rows[-1]["median_ms"], flush=True)
            report[label] = rows
            store_results("performance", report)
    http_samples = []
    with client() as held:
        token = csrf(held)
        for query in ("ZZOABA006O", "ZZ0AAA0001"):
            for sample_number in range(1, 4):
                started = time.monotonic()
                r = held.post("/match/query", json={"csrf": token, "plate": query})
                r.raise_for_status()
                result = r.json()
                http_samples.append(
                    {
                        "query": query,
                        "sample": sample_number,
                        "elapsed_http_ms": (time.monotonic() - started) * 1000,
                        "wire_bytes": r.num_bytes_downloaded,
                        "decoded_bytes": len(r.content),
                        "encoding": r.headers.get("content-encoding"),
                        "server_ms": result["elapsed_ms"],
                        "candidates": len(result["candidates"]),
                    }
                )
    report["gui_http_samples_per_query"] = 3
    report["gui_http"] = http_samples
    report["image"] = "setu-demo:local"
    store_results("performance", report)


if __name__ == "__main__":
    measure()
