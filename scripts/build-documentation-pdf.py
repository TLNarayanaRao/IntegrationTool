"""Generate the offline manual from the web guide's exact content model."""
import json
import re
import sys
from pathlib import Path
from xml.sax.saxutils import escape
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_LEFT
from reportlab.platypus import CondPageBreak, SimpleDocTemplate, Paragraph, Spacer, LongTable, TableStyle, PageBreak, Image, Table
from reportlab.platypus.tableofcontents import TableOfContents


def text(value):
    # **bold** and `code` as in the web guide; nothing else is interpreted.
    return ''.join(
        f'<b>{plain(part[2:-2].replace("`", ""))}</b>' if len(part) > 4 and part.startswith('**') and part.endswith('**')
        else f'<font name="Courier">{plain(part[1:-1])}</font>' if len(part) > 2 and part[0] == part[-1] == '`'
        else linked(part)
        for part in re.split(r'(\*\*[^*]+\*\*|`[^`\n]+`)', str(value)))


def linked(value):
    # A web address stays a link; a link to another guide becomes its name, as that file is not next to the PDF.
    def target(match):
        name, address = match.groups()
        return f'<link href="{address}" color="#006b8c">{name}</link>' if address.startswith('https://') else name
    return re.sub(r'\[([^\[\]]+)\]\((https://[^\s()]+|#[\w-]+|[\w./-]*[./][\w./#-]+)\)', target, plain(value))


def plain(value):
    return escape(str(value).translate(str.maketrans({'→': ' -> ', '—': '-', '–': '-', '…': '...', '−': '-', '’': "'", '“': '"', '”': '"'}))).replace('\n', '<br/>')


def build(source, destination):
    model = json.loads(Path(source).read_text(encoding='utf-8'))
    if model.get('manual') != 'developer':
        model['pages'] = [page for page in model['pages'] if not page.get('developer')]
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name='Body', fontName='Helvetica', fontSize=9, leading=13, spaceAfter=7, wordWrap='CJK'))
    styles.add(ParagraphStyle(name='Cell', parent=styles['Body'], fontSize=8, leading=11, spaceAfter=0))
    styles.add(ParagraphStyle(name='CodeBlock', parent=styles['Body'], fontName='Courier', fontSize=8, leading=11, backColor=colors.HexColor('#eef3f8'), borderPadding=7, spaceBefore=6, spaceAfter=10))
    styles['Heading1'].textColor = colors.HexColor('#006b8c')
    styles['Heading1'].fontSize = 20
    styles['Heading1'].leading = 25
    styles['Heading2'].fontSize = 13
    styles['Heading2'].leading = 17
    styles['Heading3'].fontSize = 10
    styles['Heading3'].leading = 14
    class Manual(SimpleDocTemplate):
        def afterFlowable(self, flowable):
            if hasattr(flowable, 'topic_key'):
                title = flowable.topic_title if hasattr(flowable, 'topic_title') else flowable.getPlainText()
                self.canv.bookmarkPage(flowable.topic_key)
                self.canv.addOutlineEntry(title, flowable.topic_key, level=0, closed=False)
                self.notify('TOCEntry', (0, title, self.page, flowable.topic_key))
    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont('Helvetica', 8)
        canvas.setFillColor(colors.HexColor('#51667b'))
        canvas.drawString(42, 24, f"MINA {model['version']} | Installed documentation | {model['fingerprint'][:12]}")
        canvas.drawRightString(553, 24, str(doc.page))
        canvas.restoreState()
    doc = Manual(str(destination), pagesize=(595,842), rightMargin=42,leftMargin=42,topMargin=42,bottomMargin=44, title='MINA ' + model.get('title', 'Product Documentation'),author='MINA')
    story=[Paragraph('MINA',styles['Title']),Paragraph('Product documentation',styles['Heading1']),Paragraph('Mediation, Integration and Automation',styles['Heading2']),Spacer(1,20),Paragraph(text(f"Version {model['version']} - {model['counts']['activities']} activities, {model['counts']['groups']} loops, {model['counts']['functions']} functions and {model['counts']['connections']} shared connection types."),styles['Body']),Paragraph('This manual and the searchable web guide share the same content. Activity tables reflect base editor contracts; selected schemas and provider modes can add fields or requirements. Read the Security section before shared or production deployment.',styles['Body']),Paragraph('Use the PDF bookmarks or the linked table of contents to navigate. Content does not certify external providers, guarantee performance, or establish production security readiness.',styles['Body']),PageBreak(),Paragraph('Contents',styles['Title'])]
    if model.get('manual') == 'developer':
        story[1] = Paragraph('Developer guide and source map', styles['Heading1'])
        story[5] = Paragraph('Repository navigation for every palette activity and core development feature. Source locations include verified search anchors and build-specific line numbers. Frontend, Python engine, native bridge and direct-export code paths are distinguished.', styles['Body'])
        story[6] = Paragraph('Use the linked contents or PDF bookmarks. Paths are relative to the repository root, not the installation directory. Edit maintained sources, add regression tests, rebuild and redistribute; do not patch generated archives as the permanent fix.', styles['Body'])
    if model.get('manual') == 'architecture':
        story[1] = Paragraph('Architecture', styles['Heading1'])
        story[4] = Paragraph(text(f"Version {model['version']}. For architects, technical leads and decision makers."), styles['Body'])
        story[5] = Paragraph('The first chapters explain the products, how they are deployed and what they depend on. The later chapters go into each product: components, data flows, protocols, state, limits and the technology used.', styles['Body'])
        story[6] = Paragraph('The same chapters are in the installed web documentation under MINA Architecture. The diagrams are images; zoom in to read the details.', styles['Body'])
    toc=TableOfContents();toc.levelStyles=[ParagraphStyle(name='ContentsEntry',fontName='Helvetica',fontSize=9,leading=12,spaceBefore=3,leftIndent=0,rightIndent=30)]
    story.extend([toc,PageBreak()])
    def diagram_scale(block):
        # Fit the text width, and leave room on the page for the heading above it.
        return min(511 / block['width'], 640 / block['height'])
    def keep_heading(following):
        # A heading starts a new page rather than standing alone at the end of one.
        block = following[0] if following else {}
        return CondPageBreak(block['height'] * diagram_scale(block) + 50 if block.get('kind') == 'diagram' else 90)
    for page in model['pages']:
        heading=Paragraph(text(page['title']),styles['Heading1']);heading.topic_key=page['id']
        if page.get('iconPdf'):
            icon_path = (Path(source).parent / page['iconPdf']).resolve()
            if not icon_path.is_relative_to(Path(source).parent.resolve()) or not icon_path.is_file():
                raise RuntimeError(f"Invalid activity icon: {page['id']}")
            icon = Image(str(icon_path), width=48, height=48, kind='proportional')
            heading = Table([[icon, heading]], colWidths=[64,447], hAlign='LEFT')
            heading.setStyle(TableStyle([('BACKGROUND',(0,0),(0,0),colors.HexColor('#102030')),('VALIGN',(0,0),(-1,-1),'MIDDLE'),('LEFTPADDING',(0,0),(0,0),8),('RIGHTPADDING',(0,0),(0,0),8),('TOPPADDING',(0,0),(0,0),8),('BOTTOMPADDING',(0,0),(0,0),8)]))
            heading.topic_key=page['id']; heading.topic_title=page['title']
        story.extend([heading,Paragraph(text(page['category']),styles['Body'])])
        for section in page['sections']:
            story.extend([keep_heading(section['blocks']),Paragraph(text(section['title']),styles['Heading2'])])
            for position, block in enumerate(section['blocks']):
                kind=block['kind']
                if kind=='diagram':
                    picture = (Path(source).parent / block['pdf']).resolve()
                    if not picture.is_relative_to(Path(source).parent.resolve()) or not picture.is_file():
                        raise RuntimeError(f"Invalid diagram: {page['id']}")
                    scale = diagram_scale(block)
                    story.extend([Spacer(1, 4), Image(str(picture), width=block['width'] * scale, height=block['height'] * scale), Spacer(1, 8)])
                elif kind=='table':
                    columns=block['columns']; rows=block['rows']
                    if not rows:
                        story.append(Paragraph('No additional fields declared for this section.',styles['Body']));continue
                    widths=[150,110,251] if len(columns)==3 else [170,341] if len(columns)==2 else [511/len(columns)]*len(columns)
                    data=[[Paragraph(text(c),styles['Cell']) for c in columns]]
                    for row in rows:data.append([Paragraph(text(row[i] if i<len(row) else ''),styles['Cell']) for i in range(len(columns))])
                    table=LongTable(data,colWidths=widths,repeatRows=1,hAlign='LEFT',splitByRow=1,splitInRow=1)
                    table.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),colors.HexColor('#dfeef4')),('VALIGN',(0,0),(-1,-1),'TOP'),('GRID',(0,0),(-1,-1),.4,colors.HexColor('#c5d1df')),('LEFTPADDING',(0,0),(-1,-1),6),('RIGHTPADDING',(0,0),(-1,-1),6),('TOPPADDING',(0,0),(-1,-1),5),('BOTTOMPADDING',(0,0),(-1,-1),5)]))
                    story.extend([table,Spacer(1,9)])
                else:
                    style=styles['CodeBlock'] if kind=='code' else styles['Heading3'] if kind=='heading' else styles['Body']
                    if kind=='heading':story.append(keep_heading(section['blocks'][position+1:]))
                    story.append(Paragraph(plain(block['text']) if kind=='code' else ('- ' if kind=='list' else '')+text(block['text']),style))
        if page.get('source'):story.append(Paragraph(text('Reference source: '+page['source']),styles['Body']))
        story.append(PageBreak())
    doc.multiBuild(story,onFirstPage=footer,onLaterPages=footer)
    from pypdf import PdfReader
    reader=PdfReader(str(destination))
    full='\n'.join(page.extract_text() or '' for page in reader.pages)
    if 'MINA' not in full or len(reader.pages)<len(model['pages']):raise RuntimeError('Incomplete PDF output')
    print(f"PDF: {len(reader.pages)} pages; {len(model['pages'])} indexed topics")


if __name__=='__main__':build(sys.argv[1],sys.argv[2])
