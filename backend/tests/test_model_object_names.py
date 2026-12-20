from uuid import uuid4
from app.model_objects import ProjectModelObjectNames


def test_own_name_is_available_but_another_casefold_duplicate_is_not():
    first,second=uuid4(),uuid4()
    names=ProjectModelObjectNames([(first,'Review'),(second,'REVIEW')])
    assert names.available('bpmnTask','Review',first)=='Review (1)'
    assert ProjectModelObjectNames([(first,'Review')]).available('bpmnTask','REVIEW',first)=='REVIEW'


def test_successive_renames_release_old_names_and_reserve_new_choices():
    first,second=uuid4(),uuid4()
    names=ProjectModelObjectNames([(first,'First'),(second,'Second')])
    assert names.rename(first,'bpmnTask','Shared')=='Shared'
    assert names.rename(second,'bpmnTask','Shared')=='Shared (1)'
    assert names.available('bpmnTask','First')=='First'
    assert names.rename(first,'bpmnTask','Shared (1)')=='Shared (1) (1)'
    assert names.available('bpmnTask','Shared')=='Shared'


def test_names_keep_casefold_suffix_length_and_display_rules():
    names=ProjectModelObjectNames([(uuid4(),'Straße'),(uuid4(),'x'*300)])
    assert names.available('bpmnTask','STRASSE')=='STRASSE (1)'
    candidate=names.available('bpmnTask','x'*400)
    assert len(candidate)==300 and candidate.endswith(' (1)')
    assert names.available('bpmnTask','  first line\nsecond line  ')=='first line'
    assert names.available('bpmnTask','')=='Bpmntask'


def test_aesthetic_names_do_not_reserve_catalogue_names_but_database_names_do():
    item=uuid4()
    names=ProjectModelObjectNames([(item,'Reserved')])
    assert names.rename(item,'rect','Decoration')=='Decoration'
    assert names.available('bpmnTask','Decoration')=='Decoration'
    assert names.available('bpmnTask','Reserved')=='Reserved'
    assert names.rename(item,'dbmlTable','Shared')=='Shared'
    assert names.available('bpmnTask','Shared')=='Shared (1)'
