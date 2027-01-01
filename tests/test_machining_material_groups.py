"""Selection and every machining consumer share the same alloy vocabulary."""
import pytest
from motor_ai_sim.machining.catalogue import material_group
from motor_ai_sim.machining.parts import METALS, propose

@pytest.mark.parametrize('grade', ['40Cr','42CrMo4','C45','45#','Cr12','Cr12MoV','SKD11','D2','S235JR','S355J2','Q235B','1.2379','1.4301','40Cr / 42CrMo4 tempered 28-32 HRC'])
def test_steel_selection_and_tools_use_one_group(grade):
    assert METALS.search(grade)
    assert material_group(grade)=='steel'
    assert propose([{'name':'Press','material':grade}])['Press']['machined']

@pytest.mark.parametrize('grade', ['6061-T6','7075-T6','2024','6082','aluminum','aluminium'])
def test_aluminium_selection_and_tools_use_one_group(grade):
    assert METALS.search(grade)
    assert material_group(grade)=='aluminium'

@pytest.mark.parametrize('grade', ['POM','PEEK','unknown','FR-4','D20','S2350','17075'])
def test_no_silent_cutting_profile_for_other_materials(grade):
    with pytest.raises(ValueError): material_group(grade)

def test_every_own_single_solid_stays_in_list_unknown_material_unticked():
    rows=propose([{'name':'Unfamiliar form','material':'unidentified'},
                  {'name':'Blank','material':''}, {'name':'Shaft seal 30x52x7','material':'Steel'},
                  {'name':'Assembly','material':'Steel','solids':2}])
    assert set(rows)=={'Unfamiliar form','Blank','Assembly'}
    assert not any(row['machined'] for row in rows.values())


def test_grade_power_limit_matches_named_steel_and_aluminium():
    import json
    from pathlib import Path
    from motor_ai_sim.machining import catalogue
    from motor_ai_sim.machining.planner.planning import mill_time,drill_feed
    rates=json.loads(Path(catalogue.__file__).with_name('default_rates.json').read_text())
    rates['machine']=catalogue.seed()['machine']
    for grade,named in [('40Cr','steel'),('D2','steel'),('2024','aluminium')]:
        rates['material']=grade
        mill=mill_time(100,50,4,rates);drill=drill_feed(4,rates)
        rates['material']=named
        assert mill==mill_time(100,50,4,rates)
        assert drill==drill_feed(4,rates)
