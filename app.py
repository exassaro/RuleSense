from flask import Flask, request, jsonify, render_template
import requests
import pandas as pd
import os
import ast
import re
from typing import Optional, List, Dict, Any
import glob
try:
    import pdfplumber
except ImportError:
    pdfplumber = None
try:
    import pytesseract
    from PIL import Image
except ImportError:
    pytesseract = None
    Image = None
try:
    import ollama
except ImportError:
    ollama = None

app = Flask(__name__)

# Load rules from CSV file
RULES_CSV_PATH = os.path.join(os.path.dirname(__file__), 'etl', 'rules.csv')
CAPTURES_DIR = os.path.join(os.path.dirname(__file__), 'etl', 'captures')
RULES_DF = None
OCR_TEXT_CACHE = None

def load_rules():
    """Load rules from CSV file into a DataFrame."""
    global RULES_DF
    if os.path.exists(RULES_CSV_PATH):
        try:
            RULES_DF = pd.read_csv(RULES_CSV_PATH)
            # Clean up the data
            RULES_DF = RULES_DF.fillna('')
            print(f"✅ Loaded {len(RULES_DF)} rules from {RULES_CSV_PATH}")
        except Exception as e:
            print(f"⚠️ Error loading rules CSV: {e}")
            RULES_DF = pd.DataFrame()
    else:
        print(f"⚠️ Rules CSV not found at {RULES_CSV_PATH}")
        RULES_DF = pd.DataFrame()

# Load rules on startup
load_rules()

def load_ocr_text_from_captures():
    """Load OCR text from PDF and TIFF files in captures directory."""
    global OCR_TEXT_CACHE
    OCR_TEXT_CACHE = []
    
    if not os.path.exists(CAPTURES_DIR):
        print(f"⚠️ Captures directory not found at {CAPTURES_DIR}")
        return
    
    # Load text from PDF files
    if pdfplumber:
        pdf_files = glob.glob(os.path.join(CAPTURES_DIR, '*.pdf'))
        for pdf_path in pdf_files:
            try:
                with pdfplumber.open(pdf_path) as pdf:
                    text_parts = []
                    for page in pdf.pages:
                        text = page.extract_text()
                        if text:
                            text_parts.append(text.strip())
                    if text_parts:
                        full_text = "\n".join(text_parts)
                        OCR_TEXT_CACHE.append({
                            'source': os.path.basename(pdf_path),
                            'text': full_text,
                            'type': 'pdf'
                        })
                        print(f"✅ Loaded text from {os.path.basename(pdf_path)}")
            except Exception as e:
                print(f"⚠️ Error loading PDF {pdf_path}: {e}")
    
    # Load text from TIFF files using OCR
    if pytesseract and Image:
        tiff_files = glob.glob(os.path.join(CAPTURES_DIR, '*.tiff')) + \
                     glob.glob(os.path.join(CAPTURES_DIR, '*.tif'))
        for tiff_path in tiff_files:
            try:
                img = Image.open(tiff_path)
                text = pytesseract.image_to_string(img)
                if text.strip():
                    OCR_TEXT_CACHE.append({
                        'source': os.path.basename(tiff_path),
                        'text': text.strip(),
                        'type': 'tiff_ocr'
                    })
                    print(f"✅ Loaded OCR text from {os.path.basename(tiff_path)}")
            except Exception as e:
                print(f"⚠️ Error loading TIFF {tiff_path}: {e}")
    
    # Load text from .txt files if any
    txt_files = glob.glob(os.path.join(CAPTURES_DIR, '*.txt'))
    for txt_path in txt_files:
        try:
            with open(txt_path, 'r', encoding='utf-8') as f:
                text = f.read().strip()
                if text:
                    OCR_TEXT_CACHE.append({
                        'source': os.path.basename(txt_path),
                        'text': text,
                        'type': 'txt'
                    })
                    print(f"✅ Loaded text from {os.path.basename(txt_path)}")
        except Exception as e:
            print(f"⚠️ Error loading TXT {txt_path}: {e}")
    
    if OCR_TEXT_CACHE:
        print(f"✅ Loaded {len(OCR_TEXT_CACHE)} OCR text sources")
    else:
        print(f"⚠️ No OCR text found in captures directory")

# Load OCR text on startup
load_ocr_text_from_captures()

def chunk_text(text: str, chunk_size: int = 1000, overlap: int = 200) -> List[str]:
    """Split text into overlapping chunks for RAG."""
    if not text:
        return []
    
    words = text.split()
    chunks = []
    
    for i in range(0, len(words), chunk_size - overlap):
        chunk = ' '.join(words[i:i + chunk_size])
        if chunk.strip():
            chunks.append(chunk.strip())
    
    return chunks

def build_rag_context(country: Optional[str], state: Optional[str], city: Optional[str], question: str) -> str:
    """Build RAG context from rules dataframe and OCR text, filtered by region."""
    context_parts = []
    
    # Build region description
    region_parts = []
    if city and city.strip():
        region_parts.append(f"City: {city}")
    if state and state.strip():
        region_parts.append(f"State: {state}")
    if country and country.strip():
        region_parts.append(f"Country: {country}")
    region_desc = ", ".join(region_parts) if region_parts else "General/All regions"
    
    # 1. Add relevant rules from dataframe (FILTERED BY REGION)
    if RULES_DF is not None and not RULES_DF.empty:
        filtered_df = RULES_DF.copy()
        
        # Filter by region - prioritize most specific
        state_specific_rules = pd.DataFrame()
        general_rules = pd.DataFrame()
        
        if state and state.strip():
            state_filter = (filtered_df['state'].str.strip().str.lower() == state.strip().lower())
            general_filter = (filtered_df['state'].str.strip().str.lower() == 'general')
            
            state_df = filtered_df[state_filter]
            general_df = filtered_df[general_filter]
            
            # Check for city-specific rules
            if city and city.strip() and not state_df.empty:
                city_filter = (state_df['city'].str.strip().str.lower() == city.strip().lower())
                city_specific = state_df[city_filter]
                if not city_specific.empty:
                    state_specific_rules = city_specific
                else:
                    state_specific_rules = state_df
            else:
                state_specific_rules = state_df
            
            general_rules = general_df
        elif country and country.strip():
            general_filter = (filtered_df['state'].str.strip().str.lower() == 'general')
            general_rules = filtered_df[general_filter]
        else:
            # No region specified, use general rules only
            general_filter = (filtered_df['state'].str.strip().str.lower() == 'general')
            general_rules = filtered_df[general_filter]
        
        # Format state-specific rules
        state_rules_text = []
        for _, row in state_specific_rules.iterrows():
            formatted_rule = format_rule(row)
            if formatted_rule:
                state_rules_text.append(formatted_rule)
        
        # Format general rules
        general_rules_text = []
        for _, row in general_rules.iterrows():
            formatted_rule = format_rule(row)
            if formatted_rule:
                general_rules_text.append(formatted_rule)
        
        # Combine rules with clear labels
        if state_rules_text or general_rules_text:
            rules_section = []
            if state_rules_text:
                rules_section.append(f"=== STATE/REGION-SPECIFIC RULES FOR: {region_desc} ===\n" + "\n".join(state_rules_text[:100]))
            if general_rules_text:
                rules_section.append(f"=== GENERAL RULES (Applicable to all regions) ===\n" + "\n".join(general_rules_text[:100]))
            
            if rules_section:
                context_parts.append("\n\n".join(rules_section))
    
    # 2. Add OCR text chunks (filtered by relevance to question and region if possible)
    if OCR_TEXT_CACHE:
        ocr_chunks = []
        for ocr_item in OCR_TEXT_CACHE:
            chunks = chunk_text(ocr_item['text'], chunk_size=1000, overlap=200)
            for chunk in chunks:
                ocr_chunks.append(f"[Source: {ocr_item['source']}]\n{chunk}")
        
        if ocr_chunks:
            # Select most relevant chunks based on question keywords and region
            q_lower = question.lower()
            q_tokens = set(re.findall(r'\b\w+\b', q_lower))
            
            # Add region tokens for better filtering
            if state and state.strip():
                q_tokens.add(state.strip().lower())
            if city and city.strip():
                q_tokens.add(city.strip().lower())
            
            scored_chunks = []
            for chunk in ocr_chunks:
                chunk_lower = chunk.lower()
                score = sum(1 for token in q_tokens if token in chunk_lower)
                if score > 0:
                    scored_chunks.append((score, chunk))
            
            # Sort by relevance and take top chunks
            scored_chunks.sort(reverse=True, key=lambda x: x[0])
            selected_chunks = [chunk for _, chunk in scored_chunks[:10]]  # Top 10 most relevant
            
            if selected_chunks:
                context_parts.append("=== ADDITIONAL CONTEXT FROM DOCUMENTS ===\n" + "\n\n".join(selected_chunks))
            elif ocr_chunks:
                # If no keyword matches, use first few chunks
                context_parts.append("=== ADDITIONAL CONTEXT FROM DOCUMENTS ===\n" + "\n\n".join(ocr_chunks[:5]))
    
    # Add region context at the beginning for clarity
    if context_parts:
        context_parts.insert(0, f"LOCATION CONTEXT: The user is asking about traffic rules for {region_desc}. Only provide answers based on the rules listed below for this specific location and general rules.")
    
    return "\n\n".join(context_parts)

def format_fine(fine_value):
    """Format fine value for display."""
    if fine_value is None or fine_value == '':
        return None
    
    # Handle dictionary format (from parsed fines)
    if isinstance(fine_value, str) and fine_value.startswith('{'):
        try:
            fine_dict = ast.literal_eval(fine_value)
            if isinstance(fine_dict, dict):
                if 'compoundable' in fine_dict:
                    return "Non-compoundable"
                if 'min' in fine_dict and 'max' in fine_dict:
                    return f"₹{fine_dict['min']:,} - ₹{fine_dict['max']:,}"
        except:
            pass
    
    # Handle numeric values
    if isinstance(fine_value, (int, float)):
        return f"₹{int(fine_value):,}"
    
    # Handle string values
    if isinstance(fine_value, str):
        # Try to extract number
        nums = re.findall(r'\d+', fine_value)
        if nums:
            return f"₹{int(nums[0]):,}"
        return fine_value
    
    return str(fine_value)

def format_rule(row):
    """Format a rule row into a readable string."""
    offense = str(row.get('offense', '')).strip()
    if not offense:
        return None
    
    parts = [offense]
    
    # Add section if available
    section = str(row.get('section', '')).strip()
    if section:
        parts.append(f"(Section: {section})")
    
    # Add fine information
    fine_first = row.get('fine_first')
    fine_second = row.get('fine_second')
    fine_first_raw = str(row.get('fine_first_raw', '')).strip()
    fine_second_raw = str(row.get('fine_second_raw', '')).strip()
    
    fine_parts = []
    if fine_first_raw:
        fine_parts.append(f"First offense: {fine_first_raw}")
    elif fine_first:
        fine_str = format_fine(fine_first)
        if fine_str:
            fine_parts.append(f"First offense: {fine_str}")
    
    if fine_second_raw:
        fine_parts.append(f"Subsequent: {fine_second_raw}")
    elif fine_second:
        fine_str = format_fine(fine_second)
        if fine_str:
            fine_parts.append(f"Subsequent: {fine_str}")
    
    if fine_parts:
        parts.append(" | " + " | ".join(fine_parts))
    
    return " | ".join(parts)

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
    """Return (general_rules, region_specific_rules, levels) separated.
    levels contains strings among {"country", "state", "city"} indicating which layers contributed.
    Queries the CSV data loaded from ETL pipeline.
    """
    general_rules: list[str] = []
    region_specific_rules: list[str] = []
    levels: list[str] = []

    if RULES_DF is None or RULES_DF.empty:
        return general_rules, region_specific_rules, levels

    # Filter rules based on state and city
    filtered_df = RULES_DF.copy()
    
    # Separate general rules and region-specific rules
    general_df = filtered_df[filtered_df['state'].str.strip().str.lower() == 'general']
    
    # Filter by state if provided
    if state and state.strip():
        # Get state-specific rules
        state_filter = (filtered_df['state'].str.strip().str.lower() == state.strip().lower())
        state_df = filtered_df[state_filter]
        
        # Check for city-specific rules
        if city and city.strip() and not state_df.empty:
            city_filter = (state_df['city'].str.strip().str.lower() == city.strip().lower())
            city_specific = state_df[city_filter]
            if not city_specific.empty:
                region_df = city_specific
                levels.append("city")
            else:
                region_df = state_df
                levels.append("state")
        else:
            region_df = state_df
            if not state_df.empty:
                levels.append("state")
    elif country and country.strip():
        # If only country is provided, no region-specific rules
        region_df = pd.DataFrame()
        if not general_df.empty:
            levels.append("country")
    else:
        # No region specified, no region-specific rules
        region_df = pd.DataFrame()
        if not general_df.empty:
            levels.append("country")
    
    # Format general rules
    for _, row in general_df.iterrows():
        formatted_rule = format_rule(row)
        if formatted_rule:
            general_rules.append(formatted_rule)
    
    # Format region-specific rules
    for _, row in region_df.iterrows():
        formatted_rule = format_rule(row)
        if formatted_rule:
            region_specific_rules.append(formatted_rule)
    
    # Remove duplicates while preserving order
    seen_general = set()
    unique_general = []
    for rule in general_rules:
        if rule not in seen_general:
            seen_general.add(rule)
            unique_general.append(rule)
    
    seen_region = set()
    unique_region = []
    for rule in region_specific_rules:
        if rule not in seen_region:
            seen_region.add(rule)
            unique_region.append(rule)
    
    return unique_general, unique_region, levels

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

    general_rules, region_specific_rules, levels = collect_rules(country, state, city)
    return jsonify({
        'region': {
            'city': city,
            'state': state,
            'country': country,
        },
        'levels': levels,
        'general_rules': general_rules,
        'region_specific_rules': region_specific_rules,
        'rules': general_rules + region_specific_rules,  # Keep for backward compatibility
    })


@app.route('/ask', methods=['POST'])
def ask_rules():
    data = request.get_json() or {}
    question = (data.get('question') or '').strip()
    city = data.get('city') or None
    state = data.get('state') or None
    country = data.get('country') or None

    general_rules, region_specific_rules, levels = collect_rules(country, state, city)
    rules = general_rules + region_specific_rules  # Combine for backward compatibility

    if not question:
        return jsonify({
            'answer': 'Please provide a question to search for.',
            'region': {'city': city, 'state': state, 'country': country},
            'levels': levels,
            'rules': rules,
        }), 400

    # Build region description for prompt
    region_parts = []
    if city and city.strip():
        region_parts.append(f"City: {city}")
    if state and state.strip():
        region_parts.append(f"State: {state}")
    if country and country.strip():
        region_parts.append(f"Country: {country}")
    region_desc = ", ".join(region_parts) if region_parts else "General/All regions"
    
    # STEP 1: Perform direct search on offense column BEFORE building RAG context
    direct_matches = pd.DataFrame()
    context = ""
    use_direct_match = False
    rules_used = []  # Initialize rules_used list
    
    if RULES_DF is not None and not RULES_DF.empty:
        # First filter by region (same logic as collect_rules)
        filtered_df = RULES_DF.copy()
        
        if state and state.strip():
            state_filter = (filtered_df['state'].str.strip().str.lower() == state.strip().lower())
            general_filter = (filtered_df['state'].str.strip().str.lower() == 'general')
            filtered_df = filtered_df[state_filter | general_filter]
        elif country and country.strip():
            general_filter = (filtered_df['state'].str.strip().str.lower() == 'general')
            filtered_df = filtered_df[general_filter]
        else:
            # No region specified, use general rules only
            general_filter = (filtered_df['state'].str.strip().str.lower() == 'general')
            filtered_df = filtered_df[general_filter]
        
        # Filter by city if provided
        if city and city.strip() and not filtered_df.empty:
            city_filter = (filtered_df['city'].str.strip().str.lower() == city.strip().lower())
            city_specific = filtered_df[city_filter]
            if not city_specific.empty:
                filtered_df = city_specific
        
        # Now search for question in offense column (case-insensitive, regex)
        if not filtered_df.empty:
            # Extract meaningful keywords from question (remove common words)
            q_lower = question.lower()
            common_words = {'what', 'is', 'are', 'the', 'a', 'an', 'for', 'to', 'of', 'in', 'on', 'at', 'by', 'with', 'how', 'when', 'where', 'why', 'do', 'does', 'did', 'can', 'could', 'should', 'would', 'will', 'be', 'been', 'being', 'have', 'has', 'had', 'i', 'you', 'he', 'she', 'it', 'we', 'they', 'this', 'that', 'these', 'those', 'not', 'about', 'penalty', 'fine', 'rule', 'rules', 'traffic', 'driving'}
            q_tokens = re.findall(r'\b\w+\b', q_lower)
            keywords = [t for t in q_tokens if t and len(t) >= 3 and t not in common_words]
            
            # If no meaningful keywords, use the full question
            if not keywords:
                keywords = [q_lower]
            
            # Search for each keyword in offense column
            offense_matches = pd.DataFrame()
            for keyword in keywords:
                if len(keyword) >= 3:  # Only search for keywords with 3+ characters
                    matches = filtered_df[
                        filtered_df['offense'].str.contains(keyword, case=False, na=False, regex=False)
                    ]
                    if not matches.empty:
                        if offense_matches.empty:
                            offense_matches = matches
                        else:
                            # Combine matches (avoid duplicates)
                            offense_matches = pd.concat([offense_matches, matches]).drop_duplicates()
            
            # Also try searching with the full question (as substring)
            if offense_matches.empty:
                offense_matches = filtered_df[
                    filtered_df['offense'].str.contains(question, case=False, na=False, regex=False)
                ]
            
            if not offense_matches.empty:
                direct_matches = offense_matches
                use_direct_match = True
    
    # STEP 2: Build context based on whether we have direct matches
    formatted_direct_matches = []
    direct_search_answer = ""
    
    if use_direct_match and not direct_matches.empty:
        # Format direct matches
        for _, row in direct_matches.iterrows():
            formatted_rule = format_rule(row)
            if formatted_rule:
                formatted_direct_matches.append(formatted_rule)
                # Store rule info for response
                rules_used.append({
                    'offense': str(row.get('offense', '')),
                    'section': str(row.get('section', '')),
                    'state': str(row.get('state', '')),
                    'city': str(row.get('city', '')),
                    'formatted': formatted_rule
                })
        
        # Create formatted direct search answer (concise, no headers)
        if formatted_direct_matches:
            direct_search_answer = "\n".join([f"• {rule}" for rule in formatted_direct_matches])
        
        # Build RAG context with direct matches at top + OCR/Docs context
        direct_matches_section = f"=== EXACT RULE MATCH FOUND ===\n" + "\n".join(formatted_direct_matches)
        
        # Get additional context from RAG (OCR/Docs/General rules)
        rag_context = build_rag_context(country, state, city, question)
        
        # Combine: direct matches at top, then RAG context
        if rag_context:
            # Remove the location context line from RAG if it exists, we'll add our own
            rag_cleaned = rag_context
            if rag_cleaned.startswith("LOCATION CONTEXT:"):
                # Find the first double newline after location context
                parts = rag_cleaned.split("\n\n", 1)
                if len(parts) > 1:
                    rag_cleaned = parts[1]
            
            context = f"{direct_matches_section}\n\n=== CONTEXT FROM OTHER SOURCES (OCR/Docs/General rules) ===\n{rag_cleaned}"
        else:
            context = direct_matches_section
    else:
        # No direct matches: use normal RAG context
        context = build_rag_context(country, state, city, question)
    
    # Use Ollama LLM if available, otherwise fallback to keyword matching
    if ollama:
        try:
            # Prepare prompt for LLM
            if use_direct_match:
                prompt = f"""You are a traffic rules assistant. Answer the user's question by combining direct rule matches with additional context from documents and general rules to provide a comprehensive, context-aware response.

{context}

User question: {question}

CRITICAL INSTRUCTIONS:
- ALWAYS prioritize rules under 'EXACT RULE MATCH FOUND' section - these are the most relevant matches
- DO NOT ignore direct matches - if they exist, you MUST answer using them as the primary source
- Use the 'EXACT RULE MATCH FOUND' section as your primary source of information
- The 'CONTEXT FROM OTHER SOURCES' section provides additional context, examples, and related information - use this to enhance your explanation
- Provide a comprehensive, context-aware answer that:
  1. First presents the direct rule matches clearly with all details (offense, section, fines)
  2. Then adds context from other sources (OCR/Docs/General rules) to provide a complete picture
  3. Explains how the rules apply to the user's specific location ({region_desc})
  4. Includes related information that helps the user understand the full context
- Include ALL relevant details from the matched rules: offense description, section, fine amounts (first offense and subsequent offenses)
- Use information from 'CONTEXT FROM OTHER SOURCES' to provide additional clarity, examples, or related rules
- Format your answer clearly with bullet points if listing multiple rules
- Do NOT hallucinate penalties that are not shown in the rules
- Do NOT make up or infer rules that are not explicitly stated in the provided context
- If the context shows rules, you MUST answer based on those rules
- Provide a natural, conversational explanation that combines both direct matches and additional context
- Be concise and to the point - avoid unnecessary verbosity
- DO NOT include section headers like "Direct Rule Match Found", "Context-Aware Explanation", "Context from Other Sources" in your answer
- DO NOT use markdown bold formatting (**text**) - write in plain text
- Write in a clean, concise format without headers or markdown formatting

Answer:"""
            else:
                prompt = f"""You are a traffic rules assistant. Answer the user's question based ONLY on the traffic rules provided below for their specific location.

{context}

User question: {question}

CRITICAL INSTRUCTIONS:
- Answer STRICTLY using the rules in the CONTEXT above
- If a rule is present in the context, you MUST provide the information from that rule
- Do NOT say "no information found" or "rules do not contain information" if rules are present in the context
- Answer ONLY based on the rules provided above for the user's specific location ({region_desc})
- Prioritize state/region-specific rules over general rules when both are available
- If a rule is marked as "STATE/REGION-SPECIFIC", it applies to the user's location
- If a rule is marked as "GENERAL", it applies to all regions including the user's location
- Include specific details like fine amounts, sections, and state-specific rules when available
- Format your answer clearly with bullet points if listing multiple rules
- Do NOT hallucinate penalties that are not shown in the rules
- Do NOT make up or infer rules that are not explicitly stated in the provided context
- Only if NO rules are present in the context, then state: "The provided rules do not contain information about this topic for your location."
- Be concise and to the point - avoid unnecessary verbosity
- DO NOT use markdown bold formatting (**text**) - write in plain text
- Write in a clean, concise format without headers or markdown formatting

Answer:"""
            
            # Call Ollama
            response = ollama.generate(
                model="llama3",
                prompt=prompt
            )
            
            ollama_answer = response.get('response', '').strip()
            if not ollama_answer:
                raise ValueError("Empty response from Ollama")
            
            # Clean the Ollama answer (remove headers and markdown)
            ollama_answer = clean_answer_text(ollama_answer)
            
            # Combine direct search answer with Ollama/RAG answer
            if use_direct_match and direct_search_answer:
                # Combine both answers naturally without headers
                answer = f"{direct_search_answer}\n\n{ollama_answer}"
            else:
                # Only Ollama answer available
                answer = ollama_answer
            
        except Exception as e:
            print(f"⚠️ Error calling Ollama: {e}")
            # Fallback to keyword matching
            fallback_answer = fallback_keyword_search(question, country, state, city, rules)
            
            # Clean the fallback answer
            fallback_answer = clean_answer_text(fallback_answer)
            
            # Combine with direct search if available
            if use_direct_match and direct_search_answer:
                answer = f"{direct_search_answer}\n\n{fallback_answer}"
            else:
                answer = fallback_answer
    else:
        print("⚠️ Ollama not available, using keyword search fallback")
        fallback_answer = fallback_keyword_search(question, country, state, city, rules)
        
        # Clean the fallback answer
        fallback_answer = clean_answer_text(fallback_answer)
        
        # Combine with direct search if available
        if use_direct_match and direct_search_answer:
            answer = f"{direct_search_answer}\n\n{fallback_answer}"
        else:
            answer = fallback_answer
    
    # Final cleanup of the answer
    answer = clean_answer_text(answer)

    return jsonify({
        'answer': answer,
        'rules_used': rules_used,
        'region': {'city': city, 'state': state, 'country': country},
        'levels': levels,
    })

def clean_answer_text(text: str) -> str:
    """Clean answer text by removing markdown headers, formatting, and making it concise."""
    if not text:
        return text
    
    import re
    
    # Remove common section headers (case-insensitive, with various formatting)
    headers_to_remove = [
        r'\*\*Direct Rule Matches? Found\*\*:?',
        r'\*\*Direct Rule Match Found\*\*:?',
        r'\*\*Context-Aware Explanation\*\*:?',
        r'\*\*Context from Other Sources\*\*:?',
        r'\*\*Additional Information\*\*:?',
        r'Context-Aware Explanation:?',
        r'Context from Other Sources:?',
        r'Direct Rule Matches? Found:?',
        r'Direct Rule Match Found:?',
        r'Additional Information:?',
        r'Applicability:?',
        r'Related Information:?',
    ]
    
    cleaned = text
    for pattern in headers_to_remove:
        # Remove header with various formatting (case-insensitive)
        cleaned = re.sub(pattern, '', cleaned, flags=re.IGNORECASE)
    
    # Remove markdown bold formatting (**text** -> text)
    cleaned = re.sub(r'\*\*(.+?)\*\*', r'\1', cleaned)
    
    # Remove separator lines (---, ===, etc.)
    cleaned = re.sub(r'^[-=]{3,}$', '', cleaned, flags=re.MULTILINE)
    
    # Remove multiple consecutive newlines (more than 2)
    cleaned = re.sub(r'\n{3,}', '\n\n', cleaned)
    
    # Remove lines that are just whitespace or separators
    lines = cleaned.split('\n')
    cleaned_lines = []
    for line in lines:
        stripped = line.strip()
        # Skip empty lines, separator lines, or lines that are just punctuation
        if stripped and not re.match(r'^[-=*]{2,}$', stripped):
            cleaned_lines.append(line)
    
    cleaned = '\n'.join(cleaned_lines)
    
    # Clean up leading/trailing whitespace
    cleaned = cleaned.strip()
    
    return cleaned

def normalize_spelling(text: str) -> str:
    """Normalize US/UK spelling variations."""
    # US to UK spelling conversions
    replacements = {
        'color': 'colour',
        'colors': 'colours',
        'offense': 'offence',
        'offenses': 'offences',
    }
    normalized = text.lower()
    for us, uk in replacements.items():
        normalized = normalized.replace(us, uk)
    return normalized

def fallback_keyword_search(question: str, country: Optional[str], state: Optional[str], 
                           city: Optional[str], rules: List[str]) -> str:
    """Fallback keyword-based search when LLM is not available.
    Searches in full formatted rule text with spelling normalization and substring matching.
    """
    q = question.lower()
    
    # Extract tokens using regex (word boundaries)
    q_normalized = normalize_spelling(q)
    tokens = re.findall(r'\b\w+\b', q_normalized)
    
    # Filter out common words
    common_words = {'what', 'is', 'are', 'the', 'a', 'an', 'for', 'to', 'of', 'in', 'on', 'at', 'by', 'with', 'how', 'when', 'where', 'why', 'do', 'does', 'did', 'can', 'could', 'should', 'would', 'will', 'be', 'been', 'being', 'have', 'has', 'had', 'i', 'you', 'he', 'she', 'it', 'we', 'they', 'this', 'that', 'these', 'those', 'not'}
    tokens = [t for t in tokens if t and t not in common_words]
    
    # If no meaningful tokens, use all words
    if not tokens:
        tokens = re.findall(r'\b\w+\b', q_normalized)
    
    matches = []
    match_scores = []  # Store (score, rule) tuples for ranking
    
    # First, search in the provided rules list (already filtered by region)
    if rules:
        for rule in rules:
            rule_normalized = normalize_spelling(rule)  # normalize_spelling already lowercases
            # Calculate match score based on token matches
            score = sum(1 for tok in tokens if tok in rule_normalized)
            if score > 0:
                matches.append(rule)
                match_scores.append((score, rule))
    
    # Search ALL rules in the dataframe (not just filtered ones)
    # This ensures we find matches even if region filtering removed them
    if RULES_DF is not None and not RULES_DF.empty:
        for _, row in RULES_DF.iterrows():
            formatted_rule = format_rule(row)
            if not formatted_rule:
                continue
            
            # Skip if already in matches
            if formatted_rule in matches:
                continue
            
            # Search in the FULL formatted rule text
            rule_normalized = normalize_spelling(formatted_rule)  # normalize_spelling already lowercases
            
            # Calculate match score
            score = sum(1 for tok in tokens if tok in rule_normalized)
            
            # Also check for substring matches (for partial word matches)
            # This helps with cases like "prescribed colour" matching "prescribed"
            if score == 0 and tokens:
                # Try substring matching for longer tokens
                for tok in tokens:
                    if len(tok) >= 4 and tok in rule_normalized:
                        score = 1
                        break
            
            if score > 0:
                matches.append(formatted_rule)
                match_scores.append((score, formatted_rule))
    
    # Sort by score (most relevant first) and remove duplicates
    if match_scores:
        match_scores.sort(reverse=True, key=lambda x: x[0])
        unique_matches = []
        seen = set()
        for score, rule in match_scores:
            if rule not in seen:
                unique_matches.append(rule)
                seen.add(rule)
        matches = unique_matches[:10]  # Top 10 most relevant

    if matches:
        answer = "Relevant rules:\n- " + "\n- ".join(matches)
    else:
        if rules:
            answer = f"No specific matches found for '{question}'. Here are some general rules for this region:\n- " + "\n- ".join(rules[:5])
        else:
            answer = f"No rules found matching '{question}' for the selected region."

    return answer

if __name__ == '__main__':
    app.run(debug=True)
