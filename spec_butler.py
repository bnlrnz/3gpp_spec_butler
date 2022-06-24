from os import walk
from flask import Flask, render_template

host_name = "localhost"
port = 8033
all_specs = []

app = Flask(__name__)

@app.route('/', methods=['GET', 'POST'])
def hello():
    all_specs = next(walk("static"), (None, None, []))[2]
    return render_template('specs.html', specs=all_specs)
