let map;
let marker;
let currentRegion = { city: null, state: null, country: null };

// Initialize map
function initMap(lat, lng) {
    if (map) {
        map.remove();
    }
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

            // Update location info
            const locationInfo = document.getElementById("location-info");
            const locationText = document.getElementById("location-text");
            if (locationInfo && locationText) {
                locationText.innerText = `📍 You are in ${city}, ${state}, ${country}\nLatitude: ${lat}, Longitude: ${lng}`;
                locationInfo.style.display = "flex";
            }

            // Show notification
            const notificationPanel = document.getElementById("notification-panel");
            const notificationText = document.getElementById("notification-text");
            if (notificationPanel && notificationText) {
                notificationText.innerText = `Location shared successfully! You're in ${city}, ${state}`;
                notificationPanel.classList.add("show");
                setTimeout(() => {
                    notificationPanel.classList.remove("show");
                }, 3000);
            }

            currentRegion = { city, state, country };

            // Fetch rules from backend for this region
            const params = new URLSearchParams({ city, state, country });
            fetch(`/rules?${params.toString()}`)
                .then(r => r.json())
                .then(payload => {
                    const region = payload.region || { city, state, country };
                    const generalRules = Array.isArray(payload.general_rules) ? payload.general_rules : [];
                    const regionSpecificRules = Array.isArray(payload.region_specific_rules) ? payload.region_specific_rules : [];
                    const rulesEl = document.getElementById("rules");
                    
                    if (rulesEl) {
                        if (generalRules.length > 0 || regionSpecificRules.length > 0) {
                            // Build region title
                            const titleParts = [];
                            if (region.city) titleParts.push(region.city);
                            if (region.state) titleParts.push(region.state);
                            if (region.country) titleParts.push(region.country);
                            const title = titleParts.length ? titleParts.join(', ') : 'Selected Region';
                            
                            let html = `<div class="space-y-4">`;
                            html += `<h3 class="text-primary text-lg font-bold mb-3">🚦 Traffic Rules for ${title}</h3>`;
                            
                            // Display region-specific rules first (if any)
                            if (regionSpecificRules.length > 0) {
                                html += `<div class="mb-4">`;
                                html += `<h4 class="text-purple-300 text-sm font-semibold mb-2 flex items-center gap-2">`;
                                html += `<span class="material-symbols-outlined text-purple-300" style="font-size: 18px;">location_on</span>`;
                                html += `Region-Specific Rules`;
                                html += `</h4>`;
                                html += `<div class="bg-purple-500/10 border border-purple-500/30 rounded-lg p-3 space-y-2">`;
                                regionSpecificRules.forEach(rule => {
                                    html += `<div class="text-white/90 text-sm">• ${rule}</div>`;
                                });
                                html += `</div>`;
                                html += `</div>`;
                            }
                            
                            // Display general rules (if any)
                            if (generalRules.length > 0) {
                                html += `<div>`;
                                html += `<h4 class="text-primary text-sm font-semibold mb-2 flex items-center gap-2">`;
                                html += `<span class="material-symbols-outlined text-primary" style="font-size: 18px;">public</span>`;
                                html += `General Rules (Applicable to All Regions)`;
                                html += `</h4>`;
                                html += `<div class="bg-primary/10 border border-primary/30 rounded-lg p-3 space-y-2">`;
                                generalRules.forEach(rule => {
                                    html += `<div class="text-white/90 text-sm">• ${rule}</div>`;
                                });
                                html += `</div>`;
                                html += `</div>`;
                            }
                            
                            html += `</div>`;
                            rulesEl.innerHTML = html;
                        } else {
                            rulesEl.innerHTML = '<p class="text-white/60">No rules found for this region.</p>';
                        }
                    }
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
                    
                    if (!map) {
                        initMap(lat, lon);
                    } else {
                    map.setView([lat, lon], 13);
                    }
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
    if (!question) {
        const el = document.getElementById('answer');
        if (el) {
            el.innerHTML = '<p class="text-purple-400">Please enter a question.</p>';
        }
        return;
    }

    // Show loading state
    const el = document.getElementById('answer');
    if (el) {
        el.innerHTML = '<p class="text-primary">Thinking...</p>';
    }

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
        if (el) {
            el.innerHTML = ans.replace(/\n/g, '<br>');
        }
    })
    .catch(err => {
        console.error('Ask error:', err);
        if (el) {
            el.innerHTML = '<p class="text-red-400">Failed to retrieve an answer.</p>';
        }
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
    const notificationPanel = document.getElementById("notification-panel");
    const notificationText = document.getElementById("notification-text");
    if (notificationPanel && notificationText) {
        notificationText.innerHTML = '<span class="text-red-400">⚠️ Unable to retrieve your location. Please try again or search for a place.</span>';
        notificationPanel.classList.add("show");
        setTimeout(() => {
            notificationPanel.classList.remove("show");
        }, 5000);
    } else {
    alert("Unable to retrieve your location.");
    }
}
