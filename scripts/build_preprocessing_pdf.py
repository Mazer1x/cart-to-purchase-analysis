"""Dependency-free PDF compositor with embedded TrueType Cyrillic fonts.
Uses the report HTML as the text source; no browser/network needed.
"""
from pathlib import Path
from html.parser import HTMLParser
import struct,zlib,re
ROOT=Path(__file__).resolve().parents[1]
class Node:
    def __init__(self,tag='',attrs=()):self.tag=tag;self.attrs=dict(attrs);self.children=[]
    def text(self):
        s=''.join(c.text() if isinstance(c,Node) else c for c in self.children)
        return s
class Parser(HTMLParser):
    def __init__(self):super().__init__();self.root=Node();self.stack=[self.root]
    def handle_starttag(self,t,a):
        if t=='br':self.stack[-1].children.append('\n');return
        n=Node(t,a);self.stack[-1].children.append(n)
        if t not in ('meta','link','hr','img','input'):self.stack.append(n)
    def handle_endtag(self,t):
        for i in range(len(self.stack)-1,0,-1):
            if self.stack[i].tag==t:self.stack=self.stack[:i];break
    def handle_data(self,d):self.stack[-1].children.append(d)
def descendants(n,tag):
    out=[]
    for c in n.children:
        if isinstance(c,Node):
            if c.tag==tag:out.append(c)
            out.extend(descendants(c,tag))
    return out

def clean(s):
    s=s.translate(str.maketrans({'\u2011':'-','\u2013':'-','\u2014':'-','\u00a0':' '}))
    return '\n'.join(re.sub(r'[ \t\r\f\v]+',' ',x).strip() for x in s.split('\n')).strip()
class Font:
    def __init__(self,path,name):
        self.data=Path(path).read_bytes();self.name=name;d=self.data
        tabs={}
        for i in range(struct.unpack_from('>H',d,4)[0]):
            tag,_,off,length=struct.unpack_from('>4sIII',d,12+i*16);tabs[tag.decode()]=(off,length)
        head=tabs['head'][0];self.upm=struct.unpack_from('>H',d,head+18)[0]
        hh=tabs['hhea'][0];nh=struct.unpack_from('>H',d,hh+34)[0];ng=struct.unpack_from('>H',d,tabs['maxp'][0]+4)[0]
        hm=tabs['hmtx'][0];self.widths=[struct.unpack_from('>H',d,hm+4*i)[0] for i in range(nh)];self.widths += [self.widths[-1]]*(ng-nh)
        self.bbox=struct.unpack_from('>hhhh',d,head+36);self.ascent,self.descent=struct.unpack_from('>hh',d,hh+4)
        cm=tabs['cmap'][0];sub=[]
        for i in range(struct.unpack_from('>H',d,cm+2)[0]):
            platform,enc,off=struct.unpack_from('>HHI',d,cm+4+8*i);pos=cm+off;fmt=struct.unpack_from('>H',d,pos)[0]
            if fmt in (4,12):sub.append((fmt,pos))
        fmt,pos=max(sub);self.map={}
        if fmt==12:
            for i in range(struct.unpack_from('>I',d,pos+12)[0]):
                lo,hi,g=struct.unpack_from('>III',d,pos+16+12*i)
                for cp in range(lo,min(hi,65535)+1):self.map[cp]=g+cp-lo
        else:
            ns=struct.unpack_from('>H',d,pos+6)[0]//2;ends=pos+14;starts=ends+2*ns+2;deltas=starts+2*ns;ros=deltas+2*ns
            for i in range(ns):
                lo=struct.unpack_from('>H',d,starts+2*i)[0];hi=struct.unpack_from('>H',d,ends+2*i)[0];delta=struct.unpack_from('>h',d,deltas+2*i)[0];ro=struct.unpack_from('>H',d,ros+2*i)[0]
                for cp in range(lo,hi+1):
                    if cp==65535:continue
                    if ro:
                        gid=struct.unpack_from('>H',d,ros+2*i+ro+2*(cp-lo))[0]
                        if gid:gid=(gid+delta)%65536
                    else:gid=(cp+delta)%65536
                    self.map[cp]=gid
        self.used={}
    def width(self,s,size):return sum(self.widths[self.map.get(ord(c),0)] for c in s)/self.upm*size
    def encode(self,s):
        gids=[]
        for c in s:
            gid=self.map.get(ord(c),0)
            if gid==0:raise ValueError(f'No glyph {c!r}')
            self.used[gid]=ord(c);gids.append(f'{gid:04X}')
        return ''.join(gids)
FONTS={'R':Font('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf','DejaVuSans'),
       'B':Font('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf','DejaVuSans-Bold')}
PW,PH=595.276,841.89;M=48;WIDTH=PW-2*M

def wrap(s,width,font,size):
    out=[]
    for para in clean(s).split('\n'):
        line=''
        for word in para.split():
            if font.width(word,size)>width:
                if line:out.append(line);line=''
                while word and font.width(word,size)>width:
                    j=1
                    while j<len(word) and font.width(word[:j+1],size)<=width:j+=1
                    out.append(word[:j]);word=word[j:]
            test=(line+' '+word).strip()
            if line and font.width(test,size)>width:out.append(line);line=word
            else:line=test
        out.append(line)
    return out
class Canvas:
    def __init__(self,scale=1):self.ops=[];self.y=PH-49;self.scale=scale
    def text(self,s,x,y,size=10,font='R',color=(.10,.17,.22)):
        self.ops.append(f'{color[0]} {color[1]} {color[2]} rg BT /{font} {size:.3f} Tf 1 0 0 1 {x:.2f} {y:.2f} Tm <{FONTS[font].encode(s)}> Tj ET')
    def rect(self,x,y,w,h,color):self.ops.append(f'{color[0]} {color[1]} {color[2]} rg {x:.2f} {y:.2f} {w:.2f} {h:.2f} re f')
    def para(self,s,size=10,font='R',gap=7,indent=0,color=(.10,.17,.22),box=False):
        size*=self.scale;leading=size*1.36;pad=9 if box else 0
        lines=wrap(s,WIDTH-indent-pad*2,FONTS[font],size);height=len(lines)*leading+pad*2
        if box:self.rect(M,self.y-height+3,WIDTH,height,(.93,.96,.96))
        yy=self.y-pad-size
        for ln in lines:self.text(ln,M+indent+pad,yy,size,font,color);yy-=leading
        self.y-=height+gap*self.scale
    def table(self,n):
        rows=descendants(n,'tr');nc=len([x for x in rows[0].children if isinstance(x,Node) and x.tag in ('td','th')])
        proportions=[.25,.75] if nc==2 else [.5,.25,.25];widths=[WIDTH*x for x in proportions]
        self.y-=3
        for ri,row in enumerate(rows):
            cells=[x for x in row.children if isinstance(x,Node) and x.tag in ('td','th')];font='B' if ri==0 else 'R';size=9.2*self.scale;leading=size*1.35;pad=7*self.scale
            ls=[wrap(c.text(),w-pad*2,FONTS[font],size) for c,w in zip(cells,widths)]
            height=max(map(len,ls))*leading+pad*2
            if ri==0:self.rect(M,self.y-height,WIDTH,height,(.90,.94,.945))
            x=M
            for lines,w in zip(ls,widths):
                yy=self.y-pad-size
                for line in lines:self.text(line,x+pad,yy,size,font);yy-=leading
                x+=w
            self.rect(M,self.y-height,WIDTH,.5,(.81,.87,.88));self.y-=height
        self.y-=9*self.scale
    def nsm_diagram(self, node):
        root, branches = [child for child in node.children if isinstance(child, Node)]
        entries = [child for child in branches.children if isinstance(child, Node)]
        scale = self.scale
        ink, accent, fill = (.08,.26,.30), (.19,.48,.48), (.91,.95,.95)
        branch_x = M + 137
        branch_width = PW - M - branch_x
        label_size, size = 10.1*scale, 9.2*scale
        pad, gap = 7*scale, 6*scale
        blocks = []
        top = self.y - 5
        for entry in entries:
            title = descendants(entry, 'h3')[0].text()
            lines = wrap(descendants(entry, 'p')[0].text(), branch_width - 2*pad, FONTS['R'], size)
            height = 2*pad + label_size*1.35 + len(lines)*size*1.35
            blocks.append((title, lines, top, height))
            top -= height + gap
        centers = [top - height/2 for _, _, top, height in blocks]
        center = centers[1]
        root_width, root_height = 99, 46*scale
        for target in centers:
            start_x = M + root_width
            control = (start_x + branch_x)/2
            color = ' '.join(map(str, accent))
            self.ops.append(f'{color} RG 1.15 w {start_x:.2f} {center:.2f} m '
                            f'{control:.2f} {center:.2f} {control:.2f} {target:.2f} '
                            f'{branch_x:.2f} {target:.2f} c S')
        self.rect(M, center - root_height/2, root_width, root_height, fill)
        root_lines = clean(root.text()).splitlines()
        for index, line in enumerate(root_lines):
            font_size = (17 if index == 0 else 8.2)*scale
            width = FONTS['B'].width(line, font_size)
            self.text(line, M + (root_width-width)/2, center + (3 if index == 0 else -12)*scale,
                      font_size, 'B', ink)
        for title, lines, block_top, height in blocks:
            self.rect(branch_x, block_top-height, branch_width, height, fill)
            y = block_top - pad - label_size
            self.text(title, branch_x+pad, y, label_size, 'B', ink)
            for line in lines:
                y -= size*1.35
                self.text(line, branch_x+pad, y, size)
        self.y = top - 4

    def node(self,n):
        t=n.tag;cl=n.attrs.get('class','');s=clean(n.text())
        if cl=='footer':return
        if t=='div':
            if cl=='nsm-diagram':self.nsm_diagram(n)
            elif cl=='kicker':self.para(s,8.5,gap=15,color=(.32,.44,.47))
            elif cl in ('note','flow'):self.para(s,10.1,font='B' if cl=='flow' else 'R',gap=10,box=True)
        elif t=='h1':self.para(s,24,'B',gap=11,color=(.08,.22,.28))
        elif t=='h2':self.y-=5*self.scale;self.para(s,14.4,'B',gap=7,color=(.08,.26,.30))
        elif t=='h3':self.y-=2*self.scale;self.para(s,11.1,'B',gap=5)
        elif t=='p':self.para(s,8.5 if cl=='path' else 9.1 if cl=='muted' else 9.5 if cl=='small' else 10.1,gap=7)
        elif t in ('ul','ol'):
            i=0
            for child in n.children:
                if isinstance(child,Node) and child.tag=='li':
                    i+=1;self.para((f'{i}. ' if t=='ol' else '• ')+child.text(),9.7,gap=5,indent=7)
        elif t=='table':self.table(n)

parser=Parser();parser.feed((ROOT/'output/pdf/data_preprocessing_report.html').read_text());pages=descendants(parser.root,'section')
assert pages
canvases=[]
for i,p in enumerate(pages,1):
    for scale in [1,.97,.94,.91,.88]:
        c=Canvas(scale)
        for n in p.children:
            if isinstance(n,Node):c.node(n)
        if c.y>=58:break
    if c.y<58:raise ValueError((i,c.y))
    c.rect(M,36,WIDTH,.6,(.81,.87,.88));c.text('Обработка данных / обновлено 27.12.2026',M,22,7.5,color=(.36,.46,.50));c.text(f'{i} / {len(pages)}',PW-M-25,22,7.5,color=(.36,.46,.50))
    canvases.append(c);print('page',i,'scale',scale,'bottom',round(c.y,1))
objects=[]
def obj(b):objects.append(b if isinstance(b,bytes) else b.encode());return len(objects)
def stream(data,extra=''):
    enc=zlib.compress(data);return obj(f'<< /Length {len(enc)} /Filter /FlateDecode {extra} >>\nstream\n'.encode()+enc+b'\nendstream')
root_id=obj('');pages_id=obj('');font_ids={}
for label,font in FONTS.items():
    fileid=stream(font.data,f'/Length1 {len(font.data)}')
    bbox=' '.join(str(round(v/font.upm*1000)) for v in font.bbox)
    desc=obj(f'<< /Type /FontDescriptor /FontName /{font.name} /Flags 32 /FontBBox [{bbox}] /ItalicAngle 0 /Ascent {round(font.ascent/font.upm*1000)} /Descent {round(font.descent/font.upm*1000)} /CapHeight 730 /StemV 80 /FontFile2 {fileid} 0 R >>')
    widths=' '.join(f'{g} [{font.widths[g]/font.upm*1000:.2f}]' for g in sorted(font.used))
    cid=obj(f'<< /Type /Font /Subtype /CIDFontType2 /BaseFont /{font.name} /CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> /FontDescriptor {desc} 0 R /DW 1000 /W [{widths}] /CIDToGIDMap /Identity >>')
    cmap='/CIDInit /ProcSet findresource begin\n12 dict begin\nbegincmap\n/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n/CMapName /Adobe-Identity-UCS def\n/CMapType 2 def\n1 begincodespacerange\n<0000> <FFFF>\nendcodespacerange\n'
    pairs=list(sorted(font.used.items()))
    for k in range(0,len(pairs),100):
        part=pairs[k:k+100];cmap+=f'{len(part)} beginbfchar\n'+''.join(f'<{g:04X}> <{cp:04X}>\n' for g,cp in part)+'endbfchar\n'
    cmap+='endcmap\nCMapName currentdict /CMap defineresource pop\nend\nend'
    cmapid=stream(cmap.encode());font_ids[label]=obj(f'<< /Type /Font /Subtype /Type0 /BaseFont /{font.name} /Encoding /Identity-H /DescendantFonts [{cid} 0 R] /ToUnicode {cmapid} 0 R >>')
pageids=[]
for c in canvases:
    cont=stream(('\n'.join(c.ops)).encode());res=' '.join(f'/{k} {v} 0 R' for k,v in font_ids.items())
    pageids.append(obj(f'<< /Type /Page /Parent {pages_id} 0 R /MediaBox [0 0 {PW} {PH}] /Resources << /Font << {res} >> >> /Contents {cont} 0 R >>'))
objects[root_id-1]=f'<< /Type /Catalog /Pages {pages_id} 0 R >>'.encode()
objects[pages_id-1]=f'<< /Type /Pages /Count {len(pageids)} /Kids [{" ".join(f"{p} 0 R" for p in pageids)}] >>'.encode()
info=obj('<< /Title (eCommerce Data Preprocessing Report) /Author (eCommerce Analytics) /Creator (Python PDF compositor) >>')
out=bytearray(b'%PDF-1.7\n%\xe2\xe3\xcf\xd3\n');offsets=[0]
for i,data in enumerate(objects,1):offsets.append(len(out));out+=f'{i} 0 obj\n'.encode()+data+b'\nendobj\n'
xref=len(out);out+=f'xref\n0 {len(objects)+1}\n0000000000 65535 f \n'.encode()
for off in offsets[1:]:out+=f'{off:010d} 00000 n \n'.encode()
out+=f'trailer\n<< /Size {len(objects)+1} /Root {root_id} 0 R /Info {info} 0 R >>\nstartxref\n{xref}\n%%EOF\n'.encode()
path=ROOT/'output/pdf/data_preprocessing_report.pdf';path.write_bytes(out);print(path,len(out))
