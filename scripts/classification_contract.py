"""Versioned additive provenance extension; original research contracts stay read-only."""
import copy

METHODS=('gemini_semantic','ollama_semantic')

def extended(schema):
    schema=copy.deepcopy(schema)
    schema['properties']['classification_method']['enum']+=list(METHODS)
    schema['properties']['evidence']['items']['properties']['method']['enum']+=list(METHODS)
    return schema
