import json
import os

def test_model_assignment():
    # Load config
    with open('/home/josh/The-Library/config/models.json', 'r') as f:
        config = json.load(f)
    
    # Extract nvidia_rotating list
    nvidia_rotating = config.get('nvidia_rotating', [])
    
    # Filter models that have ":free" suffix (indicating free quota)
    free_models = [model for model in nvidia_rotating if model.endswith(':free')]
    
    # Ensure there is at least one free model
    assert len(free_models) > 0, "No free nvidia models found in config"
    
    # Pick the first free model (simulate panel assignment)
    assigned_model = free_models[0]
    
    # Verify that the assigned model is in the list
    assert assigned_model in nvidia_rotating, "Assigned model not in nvidia_rotating list"
    
    # Optional: print the assigned model for log
    print(f"Assigned model for panel: {assigned_model}")

if __name__ == "__main__":
    test_model_assignment()