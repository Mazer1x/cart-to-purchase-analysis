"""Re-evaluate relative-J tolerance on existing cleaned H=7 block scores."""
import json,csv,argparse
from pathlib import Path
from render_cart_buy_validation import Scripts
ROOT=Path(__file__).resolve().parents[1]
parser_args=argparse.ArgumentParser()
parser_args.add_argument('--horizon',type=int,choices=[7,14],default=7)
args=parser_args.parse_args()
base_name='fortnight_window_validation_unique'+('_h7' if args.horizon==7 else '')
BASE=ROOT/'notebooks/purchase_return_analysis'/base_name
out_name=f'fortnight_window_validation_unique_h{args.horizon}_p90'
OUT=ROOT/'notebooks/purchase_return_analysis'/out_name;OUT.mkdir(parents=True,exist_ok=True)
r=json.loads((BASE/'results.json').read_text());threshold=.9
blocks=[];common=set(range(1,91));full=set(common)
for b in r['blocks']:
    near=[x['window_days'] for x in r['curves'] if x['block']==b['block'] and x['share_of_block_max']>=threshold]
    ranges=[]
    for w in near:
        if ranges and w==ranges[-1][1]+1:ranges[-1][1]=w
        else:ranges.append([w,w])
    row={k:v for k,v in b.items() if k not in ['allowed_windows_95pct','allowed_ranges_95pct']}
    row.update(allowed_windows=near,allowed_ranges=ranges)
    blocks.append(row);common&=set(near)
    if b['full_block']:full&=set(near)
    assert set(b['allowed_windows_95pct'])<=set(near)
result=dict(metadata={**r['metadata'],'threshold':threshold,'source':f'Existing cleaned H={args.horizon} scores; no changes to dates or J.'},
    blocks=blocks,curves=r['curves'],common_allowed_windows=sorted(common),common_allowed_full_blocks=sorted(full),
    selected_window=min(common) if common else None)
(OUT/'results.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
with (OUT/'block_summary.csv').open('w',newline='') as f:
    wr=csv.DictWriter(f,fieldnames=list(blocks[0]));wr.writeheader();wr.writerows(blocks)
fig=json.loads((BASE/'normalized_blocks.plotly.json').read_text())
fig['data'][0]['colorscale']=[[0,'#eeeeee'],[threshold-.000001,'#eeeeee'],[threshold,'#b8e4d4'],[1,'#006d57']]
fig['layout']['title']['text']=fig['layout']['title']['text'].replace('≥95%','≥90%')
(OUT/'normalized_blocks.plotly.json').write_text(json.dumps(fig,ensure_ascii=False))
parser=Scripts();parser.feed((ROOT/'notebooks/purchase_return_analysis/daily_repeat_increment.html').read_text());bundle=max(parser.scripts,key=len)
(OUT/'ten_blocks.html').write_text('<!doctype html><meta charset="utf-8"><title>H='+str(args.horizon)+', 90%</title><script>'+bundle+'</script><div id="p"></div><script>Plotly.newPlot("p",'+json.dumps(fig['data'],ensure_ascii=False)+','+json.dumps(fig['layout'],ensure_ascii=False)+',{responsive:true});</script>')
nbp=ROOT/'notebooks/Untitled.ipynb';nb=json.loads(nbp.read_text());cell_id=f'fortnight-h{args.horizon}-p90'
ids={cell_id+'-note',cell_id}
nb['cells']=[c for c in nb['cells'] if c.get('id') not in ids]
source="""from pathlib import Path
import json
from IPython.display import display
p90_dir=Path('purchase_return_analysis/fortnight_window_validation_unique_h7_p90')
display({'application/vnd.plotly.v1+json':json.loads((p90_dir/'normalized_blocks.plotly.json').read_text())},raw=True)
p90_result=json.loads((p90_dir/'results.json').read_text())
for b in p90_result['blocks']:
    print(b['block'], b['start'], b['end'], b['allowed_ranges'])
print('Пересечение всех блоков:',p90_result['common_allowed_windows'])
"""
source=source.replace('fortnight_window_validation_unique_h7_p90',out_name)
nb['cells'].extend([dict(cell_type='markdown',id=cell_id+'-note',metadata={},source=[
    f'### H={args.horizon}: 10 блоков по 2 недели, допуск ≥90% максимума J\n',
    'Даты, очистка и J прежние; изменён только допуск с 95% на 90%. Последний блок 11 дней. ',
    'Общее пересечение пустое; ранняя ограниченная предыстория по-прежнему влияет на первые блоки.\n']),
    dict(cell_type='code',id=cell_id,metadata={},execution_count=None,source=source.splitlines(keepends=True),outputs=[dict(output_type='display_data',data={'application/vnd.plotly.v1+json':fig},metadata={})])])
nbp.write_text(json.dumps(nb,ensure_ascii=False,indent=1)+'\n')
print('common',sorted(common),'full',sorted(full))
for b in blocks:print(b['block'],b['allowed_ranges'])
