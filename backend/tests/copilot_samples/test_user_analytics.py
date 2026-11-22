import os
import json

def add_user_to_group(username, group=None):
    if group is None:
        group = []
    group.append(username)
    return group

def load_config(filename):
    path = os.path.join("configs", filename)
    try:
        with open(path, 'r') as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}

def generate_report(user_id, score):
    message = f"User {user_id} scored: {score}"
    return message

def get_top_performers(scores):
    results = []
    for i in range(len(scores)):
        if scores[i] > 90:
            results.append(scores[i])
    return results

def cleanup_data(data):
    for key in list(data.keys()):
        if data[key] is None:
            del data[key]
    return data

if __name__ == "__main__":
    g1 = add_user_to_group("Alice")
    g2 = add_user_to_group("Bob")
    print(f"Group 1: {g1}")
    
    print(generate_report(101, 95))
    
    print(get_top_performers([85, 92, 98, 76]))
