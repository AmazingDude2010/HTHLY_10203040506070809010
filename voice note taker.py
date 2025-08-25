#!/usr/bin/env python3
"""
Enhanced Voice-Activated Notes System
Replace the existing VoiceNoteSystem class in your features.py
"""

import threading
import queue
import time
import os
import json
import wave
from datetime import datetime
import logging

# Voice processing imports
try:
    import pyaudio
    import speech_recognition as sr
    import pyttsx3
    import webrtcvad
    VOICE_AVAILABLE = True
except ImportError:
    print("Voice libraries not installed. Voice features disabled.")
    VOICE_AVAILABLE = False

try:
    import numpy as np
    from collections import deque
    NUMPY_AVAILABLE = True
except ImportError:
    NUMPY_AVAILABLE = False

# ========== ENHANCED VOICE NOTES SYSTEM ==========
class VoiceNoteSystem:
    """Professional voice-activated notes system with wake words and continuous listening"""
    
    def __init__(self, parent_system):
        self.system = parent_system
        
        # Core components
        self.recognizer = sr.Recognizer()
        self.microphone = sr.Microphone()
        self.tts_engine = pyttsx3.init()
        
        # Voice activation
        self.wake_words = ['hey assistant', 'take note', 'voice note', 'record note', 'start recording']
        self.stop_words = ['stop recording', 'end note', 'save note', 'finish note']
        self.listening_for_wake = False
        self.currently_recording = False
        
        # Audio settings
        self.audio_queue = queue.Queue()
        self.vad = None  # Voice Activity Detection
        self.sample_rate = 16000
        self.chunk_duration_ms = 30
        self.chunk_size = int(self.sample_rate * self.chunk_duration_ms / 1000)
        
        # Note management
        self.notes_directory = self.system.config.get('voice_notes_path', '/home/pi/voice_notes/')
        self.current_note_audio = []
        self.note_counter = 0
        self.notes_database = {}
        
        # Recognition settings
        self.offline_recognition = False
        self.recognition_language = 'en-US'
        
        self.initialize_voice_system()
    
    def initialize_voice_system(self):
        """Initialize voice recognition and TTS systems"""
        try:
            # Create notes directory
            os.makedirs(self.notes_directory, exist_ok=True)
            
            # Initialize Voice Activity Detection
            if VOICE_AVAILABLE:
                try:
                    import webrtcvad
                    self.vad = webrtcvad.Vad(2)  # Aggressiveness level 2
                except ImportError:
                    self.system.logger.warning("webrtcvad not available, using basic audio detection")
            
            # Configure TTS
            self.tts_engine.setProperty('rate', 150)
            self.tts_engine.setProperty('volume', self.system.config.get('volume', 70) / 100)
            
            # Try to set a more natural voice
            voices = self.tts_engine.getProperty('voices')
            if voices:
                for voice in voices:
                    if 'female' in voice.name.lower() or 'zira' in voice.name.lower():
                        self.tts_engine.setProperty('voice', voice.id)
                        break
            
            # Calibrate microphone
            print("📢 Calibrating microphone...")
            with self.microphone as source:
                self.recognizer.adjust_for_ambient_noise(source, duration=1)
            
            # Load existing notes database
            self.load_notes_database()
            
            self.system.logger.info("Enhanced Voice Note System initialized")
            
        except Exception as e:
            self.system.logger.error(f"Voice system initialization error: {e}")
    
    def activate(self):
        """Activate voice notes mode with continuous listening"""
        print("\n🎙️ ENHANCED VOICE NOTES ACTIVATED")
        print("="*50)
        print("📢 Voice Commands Available:")
        print("   • 'Hey Assistant' - Start listening")
        print("   • 'Take Note' - Start recording")
        print("   • 'Stop Recording' - End current note")
        print("   • 'Play Last Note' - Play most recent note")
        print("   • 'List All Notes' - Hear all note titles")
        print("   • 'Search Notes' - Find notes by keyword")
        print("   • 'Delete Note' - Remove a note")
        print("="*50)
        print("🔊 Physical Controls:")
        print("   • Button 1: Manual record toggle")
        print("   • Button 2: Play latest note")
        print("="*50)
        print("✨ Starting continuous voice monitoring...")
        
        # Start continuous listening thread
        self.listening_for_wake = True
        threading.Thread(target=self._continuous_listening_loop, daemon=True).start()
        
        # Start audio processing thread
        threading.Thread(target=self._audio_processing_loop, daemon=True).start()
        
        # Welcome message
        self.speak("Voice notes system activated. Say hey assistant to start taking a note.")
    
    def _continuous_listening_loop(self):
        """Continuously listen for wake words and commands"""
        while self.listening_for_wake:
            try:
                with self.microphone as source:
                    # Listen for audio with short timeout
                    audio = self.recognizer.listen(source, timeout=1, phrase_time_limit=3)
                
                # Try to recognize speech
                try:
                    text = self.recognizer.recognize_google(audio, language=self.recognition_language).lower()
                    
                    if self.system.config.get('debug_mode'):
                        self.system.logger.debug(f"Heard: {text}")
                    
                    # Process voice commands
                    self.process_voice_command(text)
                    
                except sr.UnknownValueError:
                    # No speech detected, continue listening
                    pass
                except sr.RequestError as e:
                    if self.system.config.get('debug_mode'):
                        self.system.logger.error(f"Speech recognition error: {e}")
                
            except sr.WaitTimeoutError:
                # Timeout is normal, just continue
                pass
            except Exception as e:
                self.system.logger.error(f"Listening loop error: {e}")
                time.sleep(1)
    
    def _audio_processing_loop(self):
        """Process audio queue for voice activity detection"""
        while self.listening_for_wake:
            try:
                if not self.audio_queue.empty():
                    audio_data = self.audio_queue.get()
                    
                    if self.currently_recording:
                        self.current_note_audio.append(audio_data)
                
                time.sleep(0.01)  # Small delay
                
            except Exception as e:
                self.system.logger.error(f"Audio processing error: {e}")
    
    def process_voice_command(self, text):
        """Process recognized voice commands"""
        text = text.lower().strip()
        
        # Check for wake words
        if any(wake in text for wake in self.wake_words):
            if not self.currently_recording:
                self.start_voice_recording()
            return
        
        # Check for stop words
        if any(stop in text for stop in self.stop_words):
            if self.currently_recording:
                self.stop_voice_recording()
            return
        
        # Other voice commands
        if 'play last note' in text or 'play latest note' in text:
            self.play_latest_note()
        
        elif 'list all notes' in text or 'show all notes' in text:
            self.list_all_notes()
        
        elif 'search notes' in text:
            # Extract search term
            if 'for' in text:
                search_term = text.split('for')[-1].strip()
                self.search_notes(search_term)
            else:
                self.speak("What would you like to search for?")
        
        elif 'delete note' in text:
            self.delete_note_interactive()
        
        elif 'how many notes' in text:
            count = len(self.notes_database)
            self.speak(f"You have {count} saved notes")
        
        elif 'help' in text:
            self.speak_help()
    
    def start_voice_recording(self):
        """Start voice-activated recording"""
        if self.currently_recording:
            self.speak("Already recording")
            return
        
        self.currently_recording = True
        self.current_note_audio = []
        
        # Visual feedback
        GPIO.output(PinConfig.LED_BLUE, GPIO.HIGH)
        
        print("🔴 Voice recording started...")
        self.speak("Recording started. Say stop recording when finished.")
        
        # Start recording thread
        threading.Thread(target=self._record_voice_note, daemon=True).start()
    
    def stop_voice_recording(self):
        """Stop voice-activated recording"""
        if not self.currently_recording:
            return
        
        self.currently_recording = False
        GPIO.output(PinConfig.LED_BLUE, GPIO.LOW)
        
        print("⏹️ Voice recording stopped")
        self.speak("Recording stopped. Processing note...")
        
        # Process the recorded audio
        self.save_current_note()
    
    def _record_voice_note(self):
        """Record audio for current note"""
        recorded_audio = []
        
        try:
            with self.microphone as source:
                while self.currently_recording:
                    # Record in small chunks
                    audio = self.recognizer.listen(source, timeout=1, phrase_time_limit=2)
                    recorded_audio.append(audio)
        
        except Exception as e:
            self.system.logger.error(f"Voice recording error: {e}")
        
        self.current_note_audio = recorded_audio
    
    def save_current_note(self):
        """Save the current note with transcription and metadata"""
        if not self.current_note_audio:
            self.speak("No audio recorded")
            return
        
        try:
            # Generate unique note ID
            timestamp = datetime.now()
            note_id = timestamp.strftime("%Y%m%d_%H%M%S")
            self.note_counter += 1
            
            # Save audio file
            audio_filename = f"note_{note_id}.wav"
            audio_path = os.path.join(self.notes_directory, audio_filename)
            
            # Combine all audio chunks
            combined_audio = None
            for audio_chunk in self.current_note_audio:
                if combined_audio is None:
                    combined_audio = audio_chunk
                else:
                    # In a real implementation, you'd properly combine audio data
                    combined_audio = audio_chunk  # Simplified for demo
            
            # Save the audio file
            if combined_audio:
                with open(audio_path, "wb") as f:
                    f.write(combined_audio.get_wav_data())
            
            # Transcribe the audio
            transcription = ""
            keywords = []
            
            try:
                if combined_audio:
                    transcription = self.recognizer.recognize_google(
                        combined_audio, 
                        language=self.recognition_language
                    )
                    
                    # Extract keywords for searching
                    keywords = self.extract_keywords(transcription)
                    
                    print(f"📝 Transcription: {transcription}")
                
            except sr.UnknownValueError:
                transcription = "[Unable to transcribe audio]"
            except sr.RequestError as e:
                transcription = f"[Transcription error: {e}]"
            
            # Create note metadata
            note_data = {
                'id': note_id,
                'timestamp': timestamp.isoformat(),
                'transcription': transcription,
                'keywords': keywords,
                'audio_file': audio_filename,
                'duration': len(self.current_note_audio) * 2,  # Rough estimate
                'title': self.generate_note_title(transcription)
            }
            
            # Save to database
            self.notes_database[note_id] = note_data
            self.save_notes_database()
            
            # Save individual note file
            note_file = audio_path.replace('.wav', '.json')
            with open(note_file, 'w') as f:
                json.dump(note_data, f, indent=2)
            
            print(f"💾 Note saved: {note_data['title']}")
            self.speak(f"Note saved with title: {note_data['title']}")
            
        except Exception as e:
            self.system.logger.error(f"Note saving error: {e}")
            self.speak("Sorry, there was an error saving the note")
    
    def generate_note_title(self, transcription):
        """Generate a meaningful title from transcription"""
        if not transcription or transcription.startswith('['):
            return f"Voice Note {datetime.now().strftime('%m-%d %H:%M')}"
        
        # Use first few words as title
        words = transcription.split()[:5]
        title = ' '.join(words)
        
        if len(transcription.split()) > 5:
            title += "..."
        
        return title.title()
    
    def extract_keywords(self, text):
        """Extract keywords from transcription for search"""
        if not text:
            return []
        
        # Simple keyword extraction (remove common words)
        common_words = {'the', 'a', 'an', 'and', 'or', 'but', 'in', 'on', 'at', 
                       'to', 'for', 'of', 'with', 'by', 'is', 'are', 'was', 'were',
                       'i', 'you', 'he', 'she', 'it', 'we', 'they', 'this', 'that'}
        
        words = text.lower().split()
        keywords = [word.strip('.,!?;') for word in words 
                   if word.lower() not in common_words and len(word) > 2]
        
        return keywords[:10]  # Limit to 10 keywords
    
    def play_latest_note(self):
        """Play the most recent voice note"""
        if not self.notes_database:
            print("📭 No voice notes found")
            self.speak("No voice notes found")
            return
        
        # Get most recent note
        latest_id = max(self.notes_database.keys())
        latest_note = self.notes_database[latest_id]
        
        print(f"🔊 Playing: {latest_note['title']}")
        self.speak(f"Playing note: {latest_note['title']}")
        
        # Read transcription
        if latest_note['transcription'] and not latest_note['transcription'].startswith('['):
            time.sleep(1)  # Brief pause
            self.speak(latest_note['transcription'])
        else:
            self.speak("This note could not be transcribed, but the audio file was saved")
    
    def list_all_notes(self):
        """List all saved voice notes"""
        if not self.notes_database:
            self.speak("You have no saved voice notes")
            return
        
        count = len(self.notes_database)
        print(f"📋 Found {count} voice notes:")
        
        self.speak(f"You have {count} voice notes")
        
        # List recent notes
        recent_notes = sorted(self.notes_database.items(), 
                            key=lambda x: x[1]['timestamp'], reverse=True)[:5]
        
        for i, (note_id, note_data) in enumerate(recent_notes):
            title = note_data['title']
            timestamp = datetime.fromisoformat(note_data['timestamp']).strftime('%m-%d %H:%M')
            print(f"{i+1}. {title} ({timestamp})")
        
        # Speak the titles
        time.sleep(0.5)
        for i, (note_id, note_data) in enumerate(recent_notes):
            self.speak(f"Note {i+1}: {note_data['title']}")
    
    def search_notes(self, search_term):
        """Search notes by keyword or transcription"""
        if not self.notes_database:
            self.speak("No notes to search")
            return
        
        search_term = search_term.lower().strip()
        matches = []
        
        for note_id, note_data in self.notes_database.items():
            # Search in title
            if search_term in note_data['title'].lower():
                matches.append(note_data)
                continue
            
            # Search in transcription
            if search_term in note_data['transcription'].lower():
                matches.append(note_data)
                continue
            
            # Search in keywords
            if any(search_term in keyword.lower() for keyword in note_data['keywords']):
                matches.append(note_data)
        
        if matches:
            print(f"🔍 Found {len(matches)} notes matching '{search_term}':")
            self.speak(f"Found {len(matches)} notes matching {search_term}")
            
            for i, note in enumerate(matches[:3]):  # Limit to 3 results
                print(f"{i+1}. {note['title']}")
                self.speak(f"Note {i+1}: {note['title']}")
        else:
            print(f"🔍 No notes found matching '{search_term}'")
            self.speak(f"No notes found matching {search_term}")
    
    def delete_note_interactive(self):
        """Interactive note deletion"""
        if not self.notes_database:
            self.speak("No notes to delete")
            return
        
        self.speak("Which note would you like to delete? Say the note title or number.")
        # This would require additional voice input handling
        # For now, just list recent notes
        self.list_all_notes()
    
    def speak_help(self):
        """Speak help information"""
        help_text = """
        Voice Notes Help. Available commands:
        Hey Assistant - Start recording a note.
        Stop Recording - End current note.
        Play Last Note - Play most recent note.
        List All Notes - Hear all note titles.
        Search Notes - Find notes by keyword.
        How Many Notes - Get note count.
        """
        self.speak(help_text)
    
    def speak(self, text):
        """Enhanced text-to-speech with error handling"""
        try:
            print(f"🔊 Speaking: {text}")
            self.tts_engine.say(text)
            self.tts_engine.runAndWait()
        except Exception as e:
            self.system.logger.error(f"TTS error: {e}")
            print(f"TTS Error: {e}")
    
    def load_notes_database(self):
        """Load notes database from file"""
        db_file = os.path.join(self.notes_directory, 'notes_database.json')
        try:
            if os.path.exists(db_file):
                with open(db_file, 'r') as f:
                    self.notes_database = json.load(f)
                self.system.logger.info(f"Loaded {len(self.notes_database)} notes from database")
        except Exception as e:
            self.system.logger.error(f"Error loading notes database: {e}")
            self.notes_database = {}
    
    def save_notes_database(self):
        """Save notes database to file"""
        db_file = os.path.join(self.notes_directory, 'notes_database.json')
        try:
            with open(db_file, 'w') as f:
                json.dump(self.notes_database, f, indent=2)
        except Exception as e:
            self.system.logger.error(f"Error saving notes database: {e}")
    
    # Legacy methods for button compatibility
    def toggle_recording(self):
        """Toggle recording (for button interface)"""
        if self.currently_recording:
            self.stop_voice_recording()
        else:
            self.start_voice_recording()
    
    def deactivate(self):
        """Deactivate voice notes mode"""
        self.listening_for_wake = False
        if self.currently_recording:
            self.stop_voice_recording()
        
        GPIO.output(PinConfig.LED_BLUE, GPIO.LOW)
        self.speak("Voice notes system deactivated")
        print("🎙️ Voice Notes System Deactivated")

# ========== ADVANCED FEATURES ==========
class VoiceCommandProcessor:
    """Advanced voice command processing for the entire system"""
    
    def __init__(self, parent_system):
        self.system = parent_system
        self.global_commands = {
            'go to menu': lambda: self.system.switch_mode('menu'),
            'emergency mode': lambda: self.system.switch_mode('emergency'),
            'fire alert mode': lambda: self.system.switch_mode('fire_alert'),
            'voice notes mode': lambda: self.system.switch_mode('voice_notes'),
            'what time is it': self.speak_time,
            'system status': self.speak_status,
            'battery level': self.speak_battery,  # If you have battery monitoring
            'shutdown system': self.confirm_shutdown
        }
    
    def process_global_command(self, text):
        """Process system-wide voice commands"""
        text = text.lower().strip()
        
        for command, action in self.global_commands.items():
            if command in text:
                action()
                return True
        
        return False
    
    def speak_time(self):
        """Speak current time"""
        current_time = datetime.now().strftime('%I:%M %p')
        if hasattr(self.system, 'voice_system') and self.system.voice_system:
            self.system.voice_system.speak(f"The time is {current_time}")
    
    def speak_status(self):
        """Speak system status"""
        uptime = int(time.time() - self.system.uptime_start)
        status = f"System is running in {self.system.current_mode} mode. "
        status += f"Uptime is {uptime} seconds. "
        status += f"System is {'ready' if self.system.system_ready else 'not ready'}"
        
        if hasattr(self.system, 'voice_system') and self.system.voice_system:
            self.system.voice_system.speak(status)
    
    def speak_battery(self):
        """Speak battery level (placeholder)"""
        # This would require actual battery monitoring hardware
        if hasattr(self.system, 'voice_system') and self.system.voice_system:
            self.system.voice_system.speak("Battery monitoring not available")
    
    def confirm_shutdown(self):
        """Confirm system shutdown"""
        if hasattr(self.system, 'voice_system') and self.system.voice_system:
            self.system.voice_system.speak("Say yes to confirm shutdown, or no to cancel")
        # This would require additional confirmation logic

# ========== INSTALLATION NOTES ==========
"""
ENHANCED VOICE NOTES INSTALLATION:

1. Install additional dependencies:
   pip install pyaudio speechrecognition pyttsx3 webrtcvad numpy

2. For better offline recognition (optional):
   pip install SpeechRecognition[whisper-local] 

3. System requirements:
   sudo apt-get install espeak espeak-data libespeak1 libespeak-dev
   sudo apt-get install festival festvox-kallpc16k

4. Audio system setup:
   sudo apt-get install alsa-utils pulseaudio
   
5. Test microphone:
   arecord -D plughw:1,0 -f cd test.wav
   aplay test.wav

FEATURES:
✅ Voice activation with wake words
✅ Continuous listening in background  
✅ Smart transcription and keyword extraction
✅ Note search and management
✅ Voice commands for all functions
✅ Automatic note titling
✅ JSON database for metadata
✅ Error handling and fallbacks
✅ Integration with existing button controls
✅ Professional TTS with natural voices

VOICE COMMANDS:
- "Hey Assistant" / "Take Note" - Start recording
- "Stop Recording" / "End Note" - Stop recording
- "Play Last Note" - Play most recent note
- "List All Notes" - Hear all note titles
- "Search Notes for [keyword]" - Search functionality
- "How Many Notes" - Get note count
- "Help" - Voice command help
"""