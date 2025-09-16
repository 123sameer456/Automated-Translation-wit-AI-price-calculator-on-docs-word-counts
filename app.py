from flask import Flask, render_template, request, jsonify, redirect, url_for, session
import os
import uuid
from datetime import datetime
import json
import re
from werkzeug.utils import secure_filename
import docx
import PyPDF2
from collections import defaultdict

app = Flask(__name__)
app.secret_key = 'your-secret-key-here'
app.config['UPLOAD_FOLDER'] = 'uploads'
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024  # 16MB max file size

# Ensure upload folder exists
os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)

# Pricing configuration - per word rates (in USD)
PRICING_CONFIG = {
    'languages': {
        'arabic': {'name': 'Arabic', 'rate': 0.12},
        'english': {'name': 'English', 'rate': 0.08},
        'spanish': {'name': 'Spanish', 'rate': 0.09},
        'french': {'name': 'French', 'rate': 0.09},
        'german': {'name': 'German', 'rate': 0.10},
        'default': {'name': 'Other', 'rate': 0.10}
    },
    'turnaround': {
        'standard': {'name': 'Standard (5-7 days)', 'multiplier': 1.0},
        'express': {'name': 'Express (2-3 days)', 'multiplier': 1.5},
        'urgent': {'name': 'Urgent (24 hours)', 'multiplier': 2.0}
    },
    'ai_translation': {
        'enabled': True,
        'discount': 0.3,  # 30% discount for AI + human review
        'name': 'AI Translation + Human Review'
    }
}

# In-memory storage for POC (use database in production)
translations_db = {}
admin_stats = {
    'total_uploads': 0,
    'total_revenue': 0,
    'pending_orders': 0
}

def allowed_file(filename):
    """Check if file extension is allowed"""
    ALLOWED_EXTENSIONS = {'txt', 'pdf', 'doc', 'docx'}
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

def count_words_from_file(filepath, filename):
    """Extract text and count words from uploaded file"""
    try:
        text = ""
        file_ext = filename.rsplit('.', 1)[1].lower()
        
        if file_ext == 'txt':
            with open(filepath, 'r', encoding='utf-8') as file:
                text = file.read()
        elif file_ext == 'docx':
            doc = docx.Document(filepath)
            text = '\n'.join([paragraph.text for paragraph in doc.paragraphs])
        elif file_ext == 'pdf':
            with open(filepath, 'rb') as file:
                pdf_reader = PyPDF2.PdfReader(file)
                text = ""
                for page in pdf_reader.pages:
                    text += page.extract_text()
        elif file_ext == 'doc':
            # For .doc files, we'd need python-docx2txt or similar
            # For POC, we'll simulate word count
            text = f"Simulated content for {filename} - " * 100
    
        return count_words_multi_language(text)
    except Exception as e:
        print(f"Error processing file: {e}")
        return {'total': 0, 'languages': {}}

def count_words_multi_language(text):
    """Count words with basic language detection"""
    # Basic word counting with language detection
    words = re.findall(r'\b\w+\b', text)
    total_words = len(words)
    
    # Simple language detection based on character patterns
    arabic_words = len(re.findall(r'[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]+', text))
    english_words = len(re.findall(r'\b[A-Za-z]+\b', text))
    other_words = total_words - arabic_words - english_words
    
    language_breakdown = {}
    if arabic_words > 0:
        language_breakdown['arabic'] = arabic_words
    if english_words > 0:
        language_breakdown['english'] = english_words
    if other_words > 0:
        language_breakdown['other'] = other_words
    
    return {
        'total': total_words,
        'languages': language_breakdown
    }

def calculate_price(word_counts, turnaround='standard', use_ai=False):
    """Calculate total price based on word counts and options"""
    total_price = 0
    price_breakdown = {}
    
    for lang, count in word_counts['languages'].items():
        rate = PRICING_CONFIG['languages'].get(lang, PRICING_CONFIG['languages']['default'])['rate']
        turnaround_multiplier = PRICING_CONFIG['turnaround'][turnaround]['multiplier']
        
        base_price = count * rate * turnaround_multiplier
        
        if use_ai:
            base_price *= (1 - PRICING_CONFIG['ai_translation']['discount'])
        
        price_breakdown[lang] = {
            'words': count,
            'rate': rate,
            'price': base_price
        }
        total_price += base_price
    
    return {
        'total': round(total_price, 2),
        'breakdown': price_breakdown,
        'turnaround': turnaround,
        'ai_enabled': use_ai
    }

@app.route('/')
def index():
    """Main upload page"""
    return render_template('index.html', pricing=PRICING_CONFIG)

@app.route('/upload', methods=['POST'])
def upload_file():
    """Handle file upload and word counting"""
    if 'file' not in request.files:
        return jsonify({'error': 'No file selected'}), 400
    
    file = request.files['file']
    if file.filename == '':
        return jsonify({'error': 'No file selected'}), 400
    
    if file and allowed_file(file.filename):
        # Generate unique filename and save file
        filename = secure_filename(file.filename)
        file_id = str(uuid.uuid4())
        filepath = os.path.join(app.config['UPLOAD_FOLDER'], f"{file_id}_{filename}")
        file.save(filepath)
        
        # Count words
        word_counts = count_words_from_file(filepath, filename)
        
        if word_counts['total'] == 0:
            os.remove(filepath)  # Clean up
            return jsonify({'error': 'Could not process file or file is empty'}), 400
        
        # Store in session for checkout
        session['current_upload'] = {
            'file_id': file_id,
            'filename': filename,
            'filepath': filepath,
            'word_counts': word_counts,
            'uploaded_at': datetime.now().isoformat()
        }
        
        admin_stats['total_uploads'] += 1
        
        return jsonify({
            'success': True,
            'file_id': file_id,
            'filename': filename,
            'word_counts': word_counts
        })
    
    return jsonify({'error': 'File type not allowed'}), 400

@app.route('/calculate-price', methods=['POST'])
def calculate_price_endpoint():
    """Calculate price based on options"""
    data = request.get_json()
    
    if 'current_upload' not in session:
        return jsonify({'error': 'No file uploaded'}), 400
    
    word_counts = session['current_upload']['word_counts']
    turnaround = data.get('turnaround', 'standard')
    use_ai = data.get('use_ai', False)
    
    pricing = calculate_price(word_counts, turnaround, use_ai)
    
    return jsonify({
        'success': True,
        'pricing': pricing,
        'word_counts': word_counts
    })

@app.route('/checkout')
def checkout():
    """Checkout page"""
    if 'current_upload' not in session:
        return redirect(url_for('index'))
    
    return render_template('checkout.html', 
                         upload=session['current_upload'], 
                         pricing=PRICING_CONFIG)

@app.route('/process-order', methods=['POST'])
def process_order():
    """Process the translation order"""
    if 'current_upload' not in session:
        return jsonify({'error': 'No file uploaded'}), 400
    
    data = request.get_json()
    
    # Generate order
    order_id = str(uuid.uuid4())
    order_data = {
        'order_id': order_id,
        'file_info': session['current_upload'],
        'customer_info': data.get('customer_info', {}),
        'pricing': data.get('pricing', {}),
        'options': {
            'turnaround': data.get('turnaround', 'standard'),
            'use_ai': data.get('use_ai', False),
            'source_language': data.get('source_language', 'auto'),
            'target_language': data.get('target_language', 'english')
        },
        'status': 'pending',
        'created_at': datetime.now().isoformat()
    }
    
    # Store order
    translations_db[order_id] = order_data
    admin_stats['pending_orders'] += 1
    admin_stats['total_revenue'] += float(data.get('pricing', {}).get('total', 0))
    
    # Clear session
    session.pop('current_upload', None)
    
    return jsonify({
        'success': True,
        'order_id': order_id,
        'message': 'Order created successfully'
    })

@app.route('/admin')
def admin_dashboard():
    """Admin dashboard to view orders and stats"""
    return render_template('admin.html', 
                         orders=translations_db, 
                         stats=admin_stats,
                         pricing=PRICING_CONFIG)

@app.route('/admin/update-pricing', methods=['POST'])
def update_pricing():
    """Update pricing configuration"""
    data = request.get_json()
    
    # Update language rates
    if 'languages' in data:
        for lang, config in data['languages'].items():
            if lang in PRICING_CONFIG['languages']:
                PRICING_CONFIG['languages'][lang]['rate'] = float(config['rate'])
    
    return jsonify({'success': True, 'message': 'Pricing updated successfully'})

@app.route('/admin/order/<order_id>')
def view_order(order_id):
    """View specific order details"""
    if order_id not in translations_db:
        return "Order not found", 404
    
    return render_template('order_detail.html', order=translations_db[order_id])

if __name__ == '__main__':
    app.run(debug=True)