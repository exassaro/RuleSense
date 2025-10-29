let map;
let marker;
let currentRegion = { city: null, state: null, country: null };

// Initialize map
function initMap(lat, lng) {
    map = L.map('map').setView([lat, lng], 13);
    L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
        attribution: '© OpenStreetMap contributors'
    }).addTo(map);
}

// Show location with a marker
function showLocation(lat, lng) {
    if (marker) {
        marker.setLatLng([lat, lng]);
    } else {
        marker = L.marker([lat, lng]).addTo(map);
    }
}

// Reverse geocode to get city/state/country based on lat/lng
function reverseGeocode(lat, lng) {
    fetch(`https://nominatim.openstreetmap.org/reverse?lat=${lat}&lon=${lng}&format=json`)
        .then(response => response.json())
        .then(data => {
            const city = data.address.city || data.address.town || data.address.village || "Unknown";
            const state = data.address.state || "Unknown";
            const country = data.address.country || "Unknown";
            const popupText = `You're in ${city}, ${state}, ${country}`;

            if (marker) {
                marker.bindPopup(popupText).openPopup();
            }

            document.getElementById("location").innerText =
                `📍 You are in ${city}, ${state}, ${country}
Latitude: ${lat}, Longitude: ${lng}`;

            currentRegion = { city, state, country };

            // Fetch rules from backend for this region
            const params = new URLSearchParams({ city, state, country });
            fetch(`/rules?${params.toString()}`)
                .then(r => r.json())
                .then(payload => {
                    const region = payload.region || { city, state, country };
                    const rules = Array.isArray(payload.rules) ? payload.rules : [];
                    const titleParts = [];
                    if (region.city) titleParts.push(region.city);
                    if (region.state) titleParts.push(region.state);
                    if (region.country) titleParts.push(region.country);
                    const title = titleParts.length ? titleParts.join(', ') : 'Selected Region';
                    const body = rules.length ? rules.map(r => `• ${r}`).join('<br>') : 'No rules found for this region.';
                    document.getElementById("rules").innerHTML = `<strong>🚦 Traffic Rules for ${title}</strong><br>${body}`;
                })
                .catch(err => console.error('Rules fetch error:', err));
        })
        .catch(error => {
            console.error("Reverse geocoding error:", error);
        });
}

// Search for a place
function searchPlace() {
    const query = document.getElementById('search-bar').value;

    if (query.length > 2) {  // Trigger search after 3 characters
        fetch(`https://nominatim.openstreetmap.org/search?format=json&q=${query}`)
            .then(response => response.json())
            .then(data => {
                if (data.length > 0) {
                    const place = data[0];
                    const lat = parseFloat(place.lat);
                    const lon = parseFloat(place.lon);
                    map.setView([lat, lon], 13);
                    showLocation(lat, lon);
                    reverseGeocode(lat, lon);
                }
            })
            .catch(error => console.error("Error in search:", error));
    }
}

// Function to fetch traffic rules based on state
// Ask backend a question about the current region's rules
function askQuestion() {
    const input = document.getElementById('question-input');
    if (!input) return;
    const question = input.value.trim();
    if (!question) return;

    const payload = {
        question,
        city: currentRegion.city,
        state: currentRegion.state,
        country: currentRegion.country,
    };

    fetch('/ask', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
    })
    .then(r => r.json())
    .then(data => {
        const ans = data.answer || 'No answer available.';
        const el = document.getElementById('answer');
        if (el) el.textContent = ans;
    })
    .catch(err => {
        console.error('Ask error:', err);
        const el = document.getElementById('answer');
        if (el) el.textContent = 'Failed to retrieve an answer.';
    });
}

// Get the current location of the user
function getLocation() {
    if (navigator.geolocation) {
        navigator.geolocation.getCurrentPosition(sendLocation, showError);
    } else {
        alert("Geolocation is not supported by this browser.");
    }
}

// Send the location to be shown on the map
function sendLocation(position) {
    const lat = position.coords.latitude;
    const lng = position.coords.longitude;

    if (!map) {
        initMap(lat, lng);  // Initialize map
    } else {
        map.setView([lat, lng], 13);  // Set the map view
    }

    showLocation(lat, lng);  // Show marker for current location
    reverseGeocode(lat, lng);  // Show location info

    fetch('/send_location', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ latitude: lat, longitude: lng })
    });
}

// Handle geolocation errors
function showError(error) {
    console.error("Geolocation error:", error.message);
    alert("Unable to retrieve your location.");
}
