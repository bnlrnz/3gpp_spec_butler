from os import walk
from flask import Flask, render_template, request, jsonify
from thefuzz import fuzz, process

host_name = "localhost"
port = 8033
all_specs = []

app = Flask(__name__)
all_specs = next(walk("static"), (None, None, []))[2]
all_specs.remove(".gitkeep")
all_specs.sort()

@app.route('/', methods=['GET', 'POST'])
def hello():
    return render_template('specs.html', specs=all_specs)

@app.route('/filter', methods=['GET', 'POST'])
def filter():
    if request.method == 'POST':
        json = request.get_json()
        search_term = json['search_term']
        if len(search_term) > 1:
            filtered_specs = [s[0] for s in process.extractBests(search_term, all_specs, score_cutoff=75, limit=100)]
            return jsonify(filtered_specs)
    return jsonify(all_specs)

if __name__ == "__main__":
  app.run(debug=True)