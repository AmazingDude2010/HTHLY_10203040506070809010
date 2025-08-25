#!/usr/bin/env python3
"""
GPS Location and SMS Emergency System Enhancement
Add this to your existing features.py file
"""

import serial
import time
import threading
from datetime import datetime
import logging

# Additional imports for GPS and SMS
try:
    from twilio.rest import Client
    TWILIO_AVAILABLE = True
except ImportError:
    print("Twilio not installed. SMS via Twilio disabled.")
    TWILIO_AVAILABLE = False

try:
    import requests
    import json
    REQUESTS_AVAILABLE = True
except ImportError:
    print("Requests library not available.")
    REQUESTS_AVAILABLE = False

# ========== GPS SYSTEM ==========
class GPSSystem:
    """GPS location tracking using UART GPS module"""
    
    def __init__(self, parent_system):
        self.system = parent_system
        self.serial_port = None
        self.current_location = {'lat': None, 'lon': None, 'time': None}
        self.gps_active = False
        self.last_fix_time = None
        
        # GPS configuration
        self.gps_port = '/dev/serial0'  # Raspberry Pi UART port
        self.baud_rate = 9600
        
        # Alternative: use GPIO pins for software serial if needed
        # self.gps_rx_pin = 14
        # self.gps_tx_pin = 15
        
        self.initialize_gps()
    
    def initialize_gps(self):
        """Initialize GPS module connection"""
        try:
            self.serial_port = serial.Serial(
                port=self.gps_port,
                baudrate=self.baud_rate,
                timeout=1
            )
            self.gps_active = True
            self.system.logger.info("GPS module initialized successfully")
            
            # Start GPS reading thread
            threading.Thread(target=self._read_gps_continuously, daemon=True).start()
            
        except Exception as e:
            self.system.logger.error(f"Failed to initialize GPS: {e}")
            self.gps_active = False
            
            # Try to get location via IP geolocation as fallback
            self._get_location_by_ip()
    
    def _read_gps_continuously(self):
        """Continuously read GPS data"""
        while self.gps_active:
            try:
                if self.serial_port and self.serial_port.in_waiting > 0:
                    line = self.serial_port.readline().decode('ascii', errors='ignore').strip()
                    self._parse_nmea_sentence(line)
                
                time.sleep(0.1)
                
            except Exception as e:
                self.system.logger.error(f"GPS reading error: {e}")
                time.sleep(1)
    
    def _parse_nmea_sentence(self, sentence):
        """Parse NMEA sentences from GPS module"""
        try:
            if sentence.startswith('$GPGGA') or sentence.startswith('$GNGGA'):
                # Global Positioning System Fix Data
                parts = sentence.split(',')
                
                if len(parts) >= 15 and parts[6] != '0':  # Valid fix
                    # Extract latitude
                    if parts[2] and parts[3]:
                        lat = float(parts[2][:2]) + float(parts[2][2:]) / 60
                        if parts[3] == 'S':
                            lat = -lat
                    
                    # Extract longitude  
                    if parts[4] and parts[5]:
                        lon = float(parts[4][:3]) + float(parts[4][3:]) / 60
                        if parts[5] == 'W':
                            lon = -lon
                    
                    # Update current location
                    self.current_location = {
                        'lat': lat,
                        'lon': lon,
                        'time': datetime.now(),
                        'fix_quality': int(parts[6]),
                        'satellites': int(parts[7]) if parts[7] else 0
                    }
                    
                    self.last_fix_time = time.time()
                    
                    if self.system.config.get('debug_mode'):
                        self.system.logger.debug(f"GPS Fix: {lat:.6f}, {lon:.6f}")
            
        except Exception as e:
            self.system.logger.error(f"NMEA parsing error: {e}")
    
    def _get_location_by_ip(self):
        """Fallback: Get approximate location using IP geolocation"""
        if not REQUESTS_AVAILABLE:
            return
        
        try:
            response = requests.get('http://ip-api.com/json/', timeout=10)
            data = response.json()
            
            if data['status'] == 'success':
                self.current_location = {
                    'lat': data['lat'],
                    'lon': data['lon'],
                    'time': datetime.now(),
                    'method': 'IP_geolocation',
                    'city': data.get('city', 'Unknown'),
                    'country': data.get('country', 'Unknown')
                }
                
                self.system.logger.info(f"IP-based location: {data['city']}, {data['country']}")
        
        except Exception as e:
            self.system.logger.error(f"IP geolocation error: {e}")
    
    def get_current_location(self):
        """Get current GPS coordinates"""
        if self.current_location['lat'] is not None:
            return self.current_location
        else:
            return None
    
    def get_location_string(self):
        """Get formatted location string"""
        loc = self.get_current_location()
        if loc:
            lat, lon = loc['lat'], loc['lon']
            timestamp = loc['time'].strftime('%Y-%m-%d %H:%M:%S')
            
            # Create Google Maps link
            maps_link = f"https://www.google.com/maps?q={lat},{lon}"
            
            location_text = f"📍 Location: {lat:.6f}, {lon:.6f}\n"
            location_text += f"🕒 Time: {timestamp}\n"
            location_text += f"🗺️ Map: {maps_link}"
            
            if 'method' in loc:
                location_text += f"\n📡 Method: {loc['method']}"
            if 'satellites' in loc:
                location_text += f"\n🛰️ Satellites: {loc['satellites']}"
            
            return location_text
        else:
            return "📍 Location: Unable to determine current location"
    
    def is_location_available(self):
        """Check if location is available and recent"""
        if self.current_location['lat'] is None:
            return False
        
        # Check if location is recent (within last 5 minutes)
        if self.current_location['time']:
            age = (datetime.now() - self.current_location['time']).seconds
            return age < 300  # 5 minutes
        
        return True

# ========== SMS SYSTEM ==========
class SMSSystem:
    """SMS sending system with multiple provider support"""
    
    def __init__(self, parent_system):
        self.system = parent_system
        self.sms_available = False
        self.sms_method = None
        
        # Try to initialize SMS providers in order of preference
        if self._init_twilio():
            self.sms_method = 'twilio'
            self.sms_available = True
        elif self._init_email_sms():
            self.sms_method = 'email'
            self.sms_available = True
        
        self.system.logger.info(f"SMS initialized with method: {self.sms_method}")
    
    def _init_twilio(self):
        """Initialize Twilio SMS service"""
        if not TWILIO_AVAILABLE:
            return False
        
        try:
            # Get Twilio credentials from config
            account_sid = self.system.config.get('twilio_account_sid')
            auth_token = self.system.config.get('twilio_auth_token')
            from_number = self.system.config.get('twilio_from_number')
            
            if not all([account_sid, auth_token, from_number]):
                self.system.logger.warning("Twilio credentials not configured")
                return False
            
            self.twilio_client = Client(account_sid, auth_token)
            self.twilio_from = from_number
            
            # Test credentials
            self.twilio_client.api.accounts(account_sid).fetch()
            
            self.system.logger.info("Twilio SMS initialized successfully")
            return True
            
        except Exception as e:
            self.system.logger.error(f"Twilio initialization failed: {e}")
            return False
    
    def _init_email_sms(self):
        """Initialize email-to-SMS gateway"""
        try:
            import smtplib
            from email.mime.text import MIMEText
            
            # Get email credentials from config
            self.smtp_server = self.system.config.get('smtp_server', 'smtp.gmail.com')
            self.smtp_port = self.system.config.get('smtp_port', 587)
            self.email_username = self.system.config.get('email_username')
            self.email_password = self.system.config.get('email_password')
            
            if not all([self.email_username, self.email_password]):
                self.system.logger.warning("Email credentials not configured")
                return False
            
            self.system.logger.info("Email-to-SMS initialized successfully")
            return True
            
        except ImportError:
            self.system.logger.error("Email libraries not available")
            return False
    
    def send_sms(self, phone_number, message):
        """Send SMS using available method"""
        if not self.sms_available:
            self.system.logger.error("SMS system not available")
            return False
        
        try:
            if self.sms_method == 'twilio':
                return self._send_via_twilio(phone_number, message)
            elif self.sms_method == 'email':
                return self._send_via_email_gateway(phone_number, message)
        
        except Exception as e:
            self.system.logger.error(f"SMS sending error: {e}")
            return False
    
    def _send_via_twilio(self, phone_number, message):
        """Send SMS via Twilio"""
        try:
            message = self.twilio_client.messages.create(
                body=message,
                from_=self.twilio_from,
                to=phone_number
            )
            
            self.system.logger.info(f"SMS sent via Twilio to {phone_number}")
            return True
            
        except Exception as e:
            self.system.logger.error(f"Twilio SMS error: {e}")
            return False
    
    def _send_via_email_gateway(self, phone_number, message):
        """Send SMS via email-to-SMS gateway"""
        try:
            import smtplib
            from email.mime.text import MIMEText
            
            # Convert phone number to email (carrier-specific)
            sms_email = self._phone_to_sms_email(phone_number)
            if not sms_email:
                return False
            
            msg = MIMEText(message)
            msg['Subject'] = 'Emergency Alert'
            msg['From'] = self.email_username
            msg['To'] = sms_email
            
            server = smtplib.SMTP(self.smtp_server, self.smtp_port)
            server.starttls()
            server.login(self.email_username, self.email_password)
            server.send_message(msg)
            server.quit()
            
            self.system.logger.info(f"SMS sent via email gateway to {phone_number}")
            return True
            
        except Exception as e:
            self.system.logger.error(f"Email SMS error: {e}")
            return False
    
    def _phone_to_sms_email(self, phone_number):
        """Convert phone number to SMS email address"""
        # Common carrier SMS gateways
        carriers = {
            'verizon': '@vtext.com',
            'att': '@txt.att.net', 
            'tmobile': '@tmomail.net',
            'sprint': '@messaging.sprintpcs.com',
            'boost': '@smsmyboostmobile.com'
        }
        
        # Get carrier from config or use default
        carrier = self.system.config.get('sms_carrier', 'verizon')
        
        if carrier in carriers:
            # Clean phone number (remove non-digits)
            clean_number = ''.join(filter(str.isdigit, phone_number))
            return clean_number + carriers[carrier]
        
        return None

# ========== ENHANCED EMERGENCY BEACON ==========
class EmergencyBeacon:
    """Enhanced emergency beacon with GPS and SMS"""
    
    def __init__(self, parent_system):
        self.system = parent_system
        self.gps_system = GPSSystem(parent_system)
        self.sms_system = SMSSystem(parent_system)
        self.active = False
        self.emergency_contacts = self.system.config.get('emergency_contacts', [])
    
    def activate(self):
        """Activate emergency beacon mode"""
        print("\n🚨 EMERGENCY BEACON ACTIVATED")
        print("📍 Getting GPS location...")
        print("Button 1: Send Emergency Alert")
        print("Button 2: Send Status Update")
        print("Say 'send emergency' to trigger alert")
        
        self.active = True
        GPIO.output(PinConfig.LED_GREEN, GPIO.HIGH)
        
        # Wait a moment for GPS to get a fix
        time.sleep(2)
        
        location = self.gps_system.get_current_location()
        if location:
            print(f"✅ Location acquired: {location['lat']:.6f}, {location['lon']:.6f}")
        else:
            print("⚠️  Waiting for GPS fix...")
    
    def send_emergency_alert(self):
        """Send emergency alert to all contacts"""
        if not self.emergency_contacts:
            print("❌ No emergency contacts configured")
            return
        
        print("🚨 SENDING EMERGENCY ALERT...")
        
        # Get location
        location_text = self.gps_system.get_location_string()
        
        # Create emergency message
        timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        message = f"🚨 EMERGENCY ALERT 🚨\n"
        message += f"This is an automated emergency message.\n"
        message += f"Time: {timestamp}\n"
        message += f"{location_text}\n\n"
        message += f"Please check on me immediately!\n"
        message += f"- Assistive Technology Emergency System"
        
        # Send to all emergency contacts
        success_count = 0
        for contact in self.emergency_contacts:
            contact_name = contact.get('name', 'Unknown')
            phone = contact.get('phone')
            
            if phone:
                print(f"📱 Sending alert to {contact_name} ({phone})...")
                if self.sms_system.send_sms(phone, message):
                    success_count += 1
                    print(f"✅ Alert sent to {contact_name}")
                else:
                    print(f"❌ Failed to send alert to {contact_name}")
            
            # Small delay between messages
            time.sleep(1)
        
        print(f"📊 Emergency alerts sent: {success_count}/{len(self.emergency_contacts)}")
        
        # Log the emergency
        self.system.logger.critical(f"Emergency alert sent to {success_count} contacts")
        
        # Activate physical alerts
        self.system.activate_vibration_alert()
        
        return success_count > 0
    
    def send_status_update(self):
        """Send status update to emergency contacts"""
        print("📢 Sending status update...")
        
        location_text = self.gps_system.get_location_string()
        timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        
        message = f"📍 Status Update\n"
        message += f"Time: {timestamp}\n"
        message += f"{location_text}\n"
        message += f"System Status: OK\n"
        message += f"- Assistive Technology System"
        
        # Send to first emergency contact only for status updates
        if self.emergency_contacts:
            contact = self.emergency_contacts[0]
            phone = contact.get('phone')
            name = contact.get('name', 'Contact')
            
            if phone and self.sms_system.send_sms(phone, message):
                print(f"✅ Status update sent to {name}")
                return True
            else:
                print(f"❌ Failed to send status update to {name}")
                return False
        
        print("❌ No emergency contacts available")
        return False
    
    def update_location(self):
        """Update GPS location periodically"""
        if self.active:
            location = self.gps_system.get_current_location()
            if location and self.system.config.get('debug_mode'):
                age = (datetime.now() - location['time']).seconds
                self.system.logger.debug(f"Location age: {age}s")
    
    def deactivate(self):
        """Deactivate emergency beacon"""
        self.active = False
        GPIO.output(PinConfig.LED_GREEN, GPIO.LOW)

# ========== CONFIGURATION UPDATE ==========
def update_config_with_gps_sms():
    """Add GPS and SMS configuration options"""
    config_updates = {
        # Twilio SMS Configuration
        'twilio_account_sid': 'your_twilio_account_sid_here',
        'twilio_auth_token': 'your_twilio_auth_token_here', 
        'twilio_from_number': '+1234567890',  # Your Twilio phone number
        
        # Email-to-SMS Configuration
        'smtp_server': 'smtp.gmail.com',
        'smtp_port': 587,
        'email_username': 'your_email@gmail.com',
        'email_password': 'your_app_password_here',
        'sms_carrier': 'verizon',  # verizon, att, tmobile, sprint, boost
        
        # GPS Configuration
        'gps_port': '/dev/serial0',
        'gps_baud_rate': 9600,
        
        # Enhanced Emergency Contacts
        'emergency_contacts': [
            {
                'name': 'Primary Emergency Contact',
                'phone': '+1234567890',
                'email': 'emergency1@email.com',
                'relationship': 'Family'
            },
            {
                'name': 'Secondary Emergency Contact', 
                'phone': '+1234567891',
                'email': 'emergency2@email.com',
                'relationship': 'Friend'
            }
        ]
    }
    
    return config_updates

# ========== USAGE INSTRUCTIONS ==========
"""
SETUP INSTRUCTIONS:

1. Hardware Setup:
   - Connect GPS module to Raspberry Pi UART (pins 8, 10)
   - Enable UART in raspi-config
   - Ensure GPIO pins are properly connected

2. Software Dependencies:
   pip install pyserial twilio requests

3. Configuration:
   - Update config file with your SMS provider credentials
   - Add emergency contact phone numbers
   - Configure GPS settings if needed

4. SMS Provider Setup Options:

   Option A - Twilio (Recommended):
   - Sign up at twilio.com
   - Get Account SID, Auth Token, and phone number
   - Add credentials to config

   Option B - Email-to-SMS:
   - Use Gmail with app password
   - Configure SMTP settings
   - Set carrier gateway for contacts

5. Testing:
   - Test GPS: Check if location is acquired
   - Test SMS: Send test message to yourself
   - Test emergency: Use test mode first

6. Button Functions:
   - Button 1 in Emergency Mode: Send Emergency Alert
   - Button 2 in Emergency Mode: Send Status Update

7. Voice Commands:
   - "send emergency" - Trigger emergency alert
   - "get location" - Announce current location
   - "test gps" - Test GPS functionality
"""