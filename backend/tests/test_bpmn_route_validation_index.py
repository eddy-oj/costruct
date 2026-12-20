"""Check indexed validation against the exhaustive existing predicates."""
from dataclasses import replace
from itertools import combinations
import math
import random
import pytest
from app.bpmn import validator as v
from app.bpmn.schemas import BpmnProcessDocument


def node(key,x,y,**extra):
    return v.CanvasNodeSnapshot(id=key,semantic_key=key,node_type="bpmnTask",parent_id="P",process_id="P",lane_id=None,
        x=x,y=y,width=40,height=30,**extra)


@pytest.mark.parametrize("seed",range(8))
def test_spatial_candidates_preserve_every_exact_obstacle_and_route_relation(seed):
    rng=random.Random(seed)
    nodes=[node(f"N{i}",rng.randrange(-100,100),rng.randrange(-100,100)) for i in range(30)]
    # Extreme and legacy-invalid geometry must never hide another candidate.
    nodes += [node("large",1e12,-1e12),node("invalid",math.nan,0)]
    index=v._RouteObstacleIndex(nodes)
    routes={f"R{i:02}":[(rng.randrange(-200,200),rng.randrange(-200,200)) for _ in range(rng.randrange(2,5))] for i in range(35)}
    routes.update({"near-a":[(1e12,-1e12),(1e12+100,-1e12)],
        "near-b":[(1e12,-1e12+100),(1e12+100,-1e12+100)],
        "touch-a":[(0,0),(100,0)],"touch-b":[(100.005,0),(100.005,80)],
        "nan":[(math.nan,0),(0,0)],"inf":[(math.inf,0),(0,0)],
        "overlap":[(10,0),(90,0)]})
    candidates=set(v._candidate_route_pairs(routes))
    for key,points in routes.items():
        for first,second in zip(points,points[1:]):
            actual={n.id for n in index.query(first,second) if v._route_segment_intersects_node(first,second,n)}
            expected={n.id for n in nodes if v._route_segment_intersects_node(first,second,n)}
            assert actual==expected,(key,first,second)
    for first,second in combinations(sorted(routes),2):
        if any(v._route_segment_relation(a,b,c,d) is not None
            for a,b in zip(routes[first],routes[first][1:]) for c,d in zip(routes[second],routes[second][1:])):
            assert (first,second) in candidates,(first,second)


class ExhaustiveObstacles:
    def __init__(self,nodes):self.nodes=[n for n in nodes if n.node_type not in {"bpmnContainer","bpmnPool","bpmnLane"}]
    def query(self,first,second):return self.nodes


def exhaustive_pairs(routes):return list(combinations(sorted(routes),2))


@pytest.mark.parametrize("seed",range(8))
def test_complete_validation_report_matches_exhaustive_search_including_conversation_links(monkeypatch,seed):
    rng=random.Random(seed)
    document=BpmnProcessDocument.model_validate({"process":{"key":"P","name":"Process"},"pools":[{"key":"Q","name":"Other participant"}],
        "lanes":[{"key":"L0","name":"First lane"},{"key":"L1","name":"Second lane"}],
        "nodes":[{"key":f"N{i}","node_type":"bpmnTask","name":f"Task {i}","lane_key":"L0"} for i in range(20)],
        "flows":[{"key":f"F{i}","source_key":f"N{i}","target_key":f"N{(i+1)%20}"} for i in range(20)],
        "conversations":[{"key":"C","name":"Conversation","participant_keys":["P","Q"]}],
        "conversation_links":[{"key":"Link","participant_key":"P","conversation_key":"C"}],
        "lane_inference":{"enabled":False}})
    nodes={f"N{i}":replace(node(f"N{i}",rng.randrange(-100,200),rng.randrange(-100,200)),parent_id="L0",lane_id="L0") for i in range(20)}
    nodes.update({"P":replace(node("P",-1000,-1000),node_type="bpmnContainer",parent_id=None,width=3000,height=3000),
        "L0":replace(node("L0",-800,-600),node_type="bpmnLane",width=2000,height=1000),
        "L1":replace(node("L1",-800,400),node_type="bpmnLane",width=2000,height=1000),
        "C":replace(node("C",300,300),node_type="bpmnConversation"),
        "duplicate":replace(nodes["N0"],id="duplicate",parent_id="L1",lane_id="L1")})
    edges={}
    for i,flow in enumerate([*document.flows,*document.conversation_links]):
        source_key=flow.source_key if i<20 else "P";target_key=flow.target_key if i<20 else "C"
        start=(rng.randrange(-150,350),rng.randrange(-150,350));end=(rng.randrange(-150,350),rng.randrange(-150,350))
        points=((end[0],start[1]),) if i%3 else ((start[0],end[1]),)
        edges[flow.key]=v.CanvasEdgeSnapshot(id=flow.key,semantic_key=flow.key,source_key=source_key,target_key=target_key,
            source_port="right",target_port="left",source_offset=.5,target_offset=.5,waypoints=points,routing="smoothstep",
            source_point=start,target_point=end,manual_route=bool(i%2),flow_kind="sequence" if i<20 else "conversation_link")
    actual=v.validate_canvas_state(document,process_id="P",nodes=nodes,edges=edges).model_dump(mode="json")
    monkeypatch.setattr(v,"_RouteObstacleIndex",ExhaustiveObstacles);monkeypatch.setattr(v,"_candidate_route_pairs",exhaustive_pairs)
    expected=v.validate_canvas_state(document,process_id="P",nodes=nodes,edges=edges).model_dump(mode="json")
    assert actual==expected
    assert any(f["code"]=="persisted_flow_node_multiple_lane_membership" for f in actual["findings"])
    assert any(f["code"]=="flow_route_crossing" for f in actual["findings"])


def test_sparse_route_validation_avoids_quadratic_exact_checks(monkeypatch):
    routes={f"R{i:05}":[(i*200.,0.),(i*200.+100,0.)] for i in range(5000)}
    assert v._candidate_route_pairs(routes)==[]
    nodes=[node(f"N{i}",i*200.+120,0) for i in range(5000)]
    index=v._RouteObstacleIndex(nodes)
    total=sum(len(index.query(*points)) for points in routes.values())
    assert total<10000


@pytest.mark.parametrize("stub_length",[24,40])
def test_shared_terminal_stub_exception_matches_exhaustive_checks(monkeypatch,stub_length):
    document=BpmnProcessDocument.model_validate({"process":{"key":"P","name":"Branch"},
        "nodes":[{"key":key,"node_type":"bpmnTask","name":key} for key in ("S","A","B")],
        "flows":[{"key":"FA","source_key":"S","target_key":"A"},{"key":"FB","source_key":"S","target_key":"B"}],
        "lane_inference":{"enabled":False}})
    nodes={"P":replace(node("P",-1000,-1000),node_type="bpmnContainer",parent_id=None,width=3000,height=3000),
        "S":node("S",0,0),"A":node("A",200,-100),"B":node("B",200,100)}
    edges={key:v.CanvasEdgeSnapshot(id=key,semantic_key=key,source_key="S",target_key=target,
        source_port="right",target_port="left",source_offset=.5,target_offset=.5,
        waypoints=((40.+stub_length,15.),(40.+stub_length,end_y)),routing="smoothstep",
        source_point=(40.,15.),target_point=(200.,end_y),manual_route=True,flow_kind="sequence")
        for key,target,end_y in (("FA","A",-85.),("FB","B",115.))}
    actual=v.validate_canvas_state(document,process_id="P",nodes=nodes,edges=edges).model_dump(mode="json")
    monkeypatch.setattr(v,"_RouteObstacleIndex",ExhaustiveObstacles);monkeypatch.setattr(v,"_candidate_route_pairs",exhaustive_pairs)
    expected=v.validate_canvas_state(document,process_id="P",nodes=nodes,edges=edges).model_dump(mode="json")
    assert actual==expected
    codes={f["code"] for f in actual["findings"]}
    assert ("flow_route_overlap" in codes)==(stub_length>32)
    if stub_length<32:assert "flow_route_crossing" not in codes
