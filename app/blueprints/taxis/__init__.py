from flask import Blueprint

bp = Blueprint('taxis', __name__)

from app.blueprints.taxis import routes
