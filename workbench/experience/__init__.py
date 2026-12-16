"""Offline inspection of the Clone App evidence, with no device operations.

The canonical cases/coverage schema and ID rules live in clone/contract.json.
preview.render(data: dict) -> str. Input contains:
version (str), target (str), baseline (dict, commit:str, pairs:int),
entries (list of historical rows: id, label, source, depth:int, category,
executed:bool, verified:bool, reason, steps:list[str], frames:list[str]),
current (clone-v1 payload or null, no assumptions about completion),
review (original gap ID -> [status, reason], separate from imported coverage),
trials (list of dict: title:str, result:str, steps:list[{label,actual,status}],
pairs:int, cleanup:str), note (str).
Each historical frame is a base name frame-NNNN. An optional local_only:true
links frames/NAME.png or .xml in the same distribution. No network. Current
and historical counters are disjoint. Trials are separate observations and
do not increase either counter. No claim of acceptance based on this UI.
"""
