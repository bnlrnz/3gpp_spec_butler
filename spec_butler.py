import re
import logging
from threading import Thread
from os import walk, path
from flask import Flask, render_template, request, jsonify, send_from_directory
from thefuzz import fuzz, process
from pdfreader import SimplePDFViewer

logging.basicConfig(filename='/tmp/spec_butler.log', level=logging.INFO, format='%(asctime)s %(message)s')

class All_Specs:
    files = []
    with_title = {}
    with_title_ready = False
    with_title_processing = False
    with_title_processing_current = 0

all_specs = All_Specs()

def build_titles():
    global all_specs
    all_specs.with_title_processing = True
    all_specs.with_title.clear()
    for idx, spec in enumerate(all_specs.files):
        all_specs.with_title_processing_current = idx+1
        logging.info(f"Processing {spec} - {idx+1}/{len(all_specs.files)}")
        with open(f"static/{spec}", "rb") as fd:
            viewer = SimplePDFViewer(fd)
            viewer.navigate(1)
            viewer.render()
            title = viewer.canvas
            title_string = ""
            for s in title.strings:
                title_string += s.replace("\r\n", " ")
            title_string = re.sub(r"The present document.*.Publications Offices.",' ', title_string)
            title_string = re.sub(r"Technical Specification.*.System Aspects.",' ', title_string)
            title_string = re.sub(r"Technical Specification.*.NR;",' ', title_string)
            title_string = re.sub(r"Technical Specification.*.NG-RAN;",' ', title_string)
            title_string = re.sub(r"Technical Specification.*.Terminals;",' ', title_string)
            title_string = re.sub(r"Technical Specification.*.Project;",' ', title_string)
            title_string = re.sub(r"Technical Specification.*.Access Network;",' ', title_string)
            title_string = re.sub(r"Technical Report.*.Project;",' ', title_string)
            title_string = re.sub(r";",' ', title_string)
            title_string = re.sub(r"3GPP ",' ', title_string)
            title_string = re.sub(r"  +",' ', title_string)
            all_specs.with_title[spec] = title_string[:200]
    logging.info(f"Processing pdfs finished.")
    all_specs.with_title_ready = True

def create_app():
    global all_specs

    all_specs.files = next(walk("static"), (None, None, []))[2]
    
    if ".gitkeep" in all_specs.files:
        all_specs.files.remove(".gitkeep")
    if "favicon.svg" in all_specs.files:
        all_specs.files.remove("favicon.svg")
    
    logging.info(f"Found {len(all_specs.files)} specs.")
    
    if not all_specs.with_title_ready and not all_specs.with_title_processing:
        Thread(target=build_titles).start()
    
    return Flask(__name__)

app = create_app()

@app.route('/', methods=['GET', 'POST'])
def hello():
    search_input = request.args.get('search_input', '')
    
    global all_specs
    
    proc_text = f"Indexed document titles: {len(all_specs.files)}"
    
    if all_specs.with_title_processing_current != len(all_specs.files):
        proc_text = f"Parsing title pages: {all_specs.with_title_processing_current} of {len(all_specs.files)}"

    return render_template('specs.html', specs={}, proc_text=proc_text, search_input=search_input)

@app.route('/filter', methods=['GET', 'POST'])
def filter():
    global all_specs

    if request.method == 'POST':
        json = request.get_json()
        search_term = json['search_term']
        
        # if the search term is numeric -> use file based search
        numeric_search = search_term.replace(".", "").isnumeric()
 
        if len(search_term) >= 2:

            filtered_specs = [s[0] for s in process.extractBests(search_term, all_specs.files, score_cutoff=75, limit=100)]
            
            if all_specs.with_title_ready and len(search_term) > 2 and not numeric_search:
                filtered_titles = [s[0] for s in process.extractBests(search_term, all_specs.with_title.values(), score_cutoff=50, limit=100)]
           
                for title in filtered_titles:
                    for k, v in all_specs.with_title.items():
                        if title in v:
                            filtered_specs.append(k)

            filtered_specs = list(set(filtered_specs))
            filtered_specs.sort()
            filtered_result = {}
            for spec in filtered_specs:
                if all_specs.with_title_ready:
                    filtered_result[spec] = all_specs.with_title[spec]
                else:
                    filtered_result[spec] = spec
            return jsonify(filtered_result)
    
    if all_specs.with_title_ready:
        return jsonify(all_specs.with_title)
    else:
        return jsonify({file : file for file in all_specs.files})

@app.route('/favicon.svg')
def favicon():
    return send_from_directory(os.path.join(app.root_path, 'static'),
                               'favicon.svg', mimetype='image/vnd.microsoft.icon')

if __name__ == "__main__":
  app.run(host='0.0.0.0', port=5000)
