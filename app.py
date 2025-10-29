from flask import Flask, request, jsonify, render_template
import requests

# Simple in-memory rules data. Structure: Country -> State -> City
REGION_RULES = {
    "India": {
        "_rules": [
            "Helmet mandatory for two-wheeler riders.",
            "Seat belts mandatory for all car occupants.",
            "Default city speed limit 50 km/h unless posted otherwise.",
        ],
        "Kerala": {
            "_rules": [
                "Daytime headlight use recommended on highways.",
            ],
            "Kochi": [
                "No parking near MG Road after 6pm.",
            ],
        },
        "Delhi": {
            "_rules": [
                "Odd-even rule may be enforced during advisories — check current notifications.",
            ]
        },
        "Maharashtra": {
            "_rules": [
                "Horn prohibited in designated silence zones.",
            ]
        },
        "Karnataka": {
            "_rules": [
                "Dedicated bicycle lanes in select districts — follow local signage.",
            ]
        },
    }
}

app = Flask(__name__)

# Route for the homepage
@app.route('/')
def index():
    return render_template('index.html')

# Function for reverse geocoding
def reverse_geocode(lat, lon):
    url = f"https://nominatim.openstreetmap.org/reverse?format=json&lat={lat}&lon={lon}"
    response = requests.get(url, headers={"User-Agent": "location-app"})
    data = response.json()
    address = data.get('address', {})
    city = address.get('city', address.get('town', address.get('village', 'Unknown')))
    state = address.get('state', 'Unknown')
    country = address.get('country', 'Unknown')
    return city, state, country


def collect_rules(country: str | None, state: str | None, city: str | None):
    """Return (rules, levels) aggregated from most general to most specific.
    levels contains strings among {"country", "state", "city"} indicating which layers contributed.
    """
    rules: list[str] = []
    levels: list[str] = []

    if not country:
        return rules, levels

    country_data = REGION_RULES.get(country)
    if not country_data:
        return rules, levels

    # Country level
    country_level = country_data.get("_rules")
    if isinstance(country_level, list) and country_level:
        rules.extend(country_level)
        levels.append("country")

    # State level
    state_data = None
    if state and state in country_data:
        state_data = country_data[state]
        if isinstance(state_data, dict):
            state_level = state_data.get("_rules")
            if isinstance(state_level, list) and state_level:
                rules.extend(state_level)
                levels.append("state")
            # City level
            if city and city in state_data:
                city_level = state_data[city]
                if isinstance(city_level, list) and city_level:
                    rules.extend(city_level)
                    levels.append("city")
        elif isinstance(state_data, list) and state_data:
            rules.extend(state_data)
            levels.append("state")

    return rules, levels

# Route for receiving location data
@app.route('/send_location', methods=['POST'])
def receive_location():
    data = request.get_json()
    latitude = data.get('latitude')
    longitude = data.get('longitude')

    # Call reverse geocoding function
    city, state, country = reverse_geocode(latitude, longitude)

    print(f"User is at {city}, {state}, {country} ({latitude}, {longitude})")

    # Send back the location data along with city and country
    return jsonify({
        'latitude': latitude,
        'longitude': longitude,
        'city': city,
        'state': state,
        'country': country
    })


@app.route('/rules', methods=['GET'])
def get_rules():
    city = request.args.get('city') or None
    state = request.args.get('state') or None
    country = request.args.get('country') or None

    rules, levels = collect_rules(country, state, city)
    return jsonify({
        'region': {
            'city': city,
            'state': state,
            'country': country,
        },
        'levels': levels,
        'rules': rules,
    })


@app.route('/ask', methods=['POST'])
def ask_rules():
    data = request.get_json() or {}
    question = (data.get('question') or '').strip()
    city = data.get('city') or None
    state = data.get('state') or None
    country = data.get('country') or None

    rules, levels = collect_rules(country, state, city)

    if not question:
        return jsonify({
            'answer': 'Please provide a question to search for.',
            'region': {'city': city, 'state': state, 'country': country},
            'levels': levels,
            'rules': rules,
        }), 400

    q = question.lower()
    tokens = [t for t in q.replace('?', ' ').replace(',', ' ').split() if t]
    matches = []
    if rules:
        for rule in rules:
            text = rule.lower()
            if any(tok in text for tok in tokens):
                matches.append(rule)

    if matches:
        answer = "Relevant rules:\n- " + "\n- ".join(matches)
    else:
        if rules:
            answer = "No specific matches found. General rules:\n- " + "\n- ".join(rules[:5])
        else:
            answer = "No region-specific rules found for the selected region."

    return jsonify({
        'answer': answer,
        'region': {'city': city, 'state': state, 'country': country},
        'levels': levels,
    })

if __name__ == '__main__':
    app.run(debug=True)
