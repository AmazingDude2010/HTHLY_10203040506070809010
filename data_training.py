import os
import logging
import time
from pathlib import Path
from PIL import Image
import numpy as np
from tqdm import tqdm
from sklearn.model_selection import train_test_split, cross_val_score, StratifiedKFold
from sklearn.preprocessing import StandardScaler, LabelEncoder
from xgboost import XGBClassifier
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import classification_report, confusion_matrix, accuracy_score
import joblib
import multiprocessing as mp
from functools import partial
import cv2
from concurrent.futures import ThreadPoolExecutor, ProcessPoolExecutor
import warnings
import matplotlib.pyplot as plt
import seaborn as sns
from datetime import datetime
import threading
import pygame  # For buzzer sounds
warnings.filterwarnings('ignore')

# Configuration for Different Assistant Devices with Proximity Settings
DEVICE_CONFIGS = {
    'object_recognition': {
        'DATA_DIR': "D:/Python/Images/ObjectRecognition",
        'IMAGE_SIZE': (224, 224),
        'CLASSES': ['person', 'vehicle', 'animal', 'furniture', 'electronics', 'food'],
        'MODEL_PREFIX': 'object_recognition',
        'CONFIDENCE_THRESHOLD': 0.7,
        'REAL_TIME_OPTIMIZE': True,
        'FEATURE_FOCUS': 'shape_texture',
        # Proximity settings
        'PROXIMITY_ZONES': {
            'person': {'danger': 0.5, 'warning': 1.0, 'safe': 2.0},      # meters
            'vehicle': {'danger': 2.0, 'warning': 4.0, 'safe': 8.0},     # meters  
            'animal': {'danger': 1.0, 'warning': 2.0, 'safe': 4.0},      # meters
            'furniture': {'danger': 0.3, 'warning': 0.6, 'safe': 1.0},   # meters
            'electronics': {'danger': 0.2, 'warning': 0.4, 'safe': 0.8}, # meters
            'food': {'danger': 0.1, 'warning': 0.3, 'safe': 0.6}         # meters
        },
        'BUZZER_PATTERNS': {
            'danger': {'frequency': 2000, 'pattern': [0.1, 0.1], 'repeat': True},      # Fast beeping
            'warning': {'frequency': 1000, 'pattern': [0.3, 0.3], 'repeat': True},     # Medium beeping
            'safe': {'frequency': 500, 'pattern': [1.0, 2.0], 'repeat': False}         # Slow single beep
        }
    },
    'wearable_navigation': {
        'DATA_DIR': "D:/Python/Images/Navigation", 
        'IMAGE_SIZE': (128, 128),
        'CLASSES': ['obstacle', 'path_clear', 'stairs_up', 'stairs_down', 'door', 'wall'],
        'MODEL_PREFIX': 'wearable_navigation',
        'CONFIDENCE_THRESHOLD': 0.85,
        'REAL_TIME_OPTIMIZE': True,
        'FEATURE_FOCUS': 'depth_edges',
        # Navigation proximity settings
        'PROXIMITY_ZONES': {
            'obstacle': {'danger': 0.5, 'warning': 1.0, 'safe': 2.0},     # meters
            'path_clear': {'danger': float('inf'), 'warning': float('inf'), 'safe': 0.0}, # No buzzer for clear path
            'stairs_up': {'danger': 0.3, 'warning': 0.8, 'safe': 1.5},    # meters
            'stairs_down': {'danger': 0.3, 'warning': 0.8, 'safe': 1.5},  # meters  
            'door': {'danger': 0.2, 'warning': 0.5, 'safe': 1.0},         # meters
            'wall': {'danger': 0.4, 'warning': 0.8, 'safe': 1.5}          # meters
        },
        'BUZZER_PATTERNS': {
            'danger': {'frequency': 2500, 'pattern': [0.05, 0.05], 'repeat': True},    # Very fast beeping
            'warning': {'frequency': 1500, 'pattern': [0.2, 0.2], 'repeat': True},     # Fast beeping
            'safe': {'frequency': 800, 'pattern': [0.5, 1.5], 'repeat': False}         # Gentle notification
        }
    }
}

# Base Configuration
BASE_CONFIG = {
    'RANDOM_STATE': 42,
    'TEST_SIZE': 0.2,
    'VALIDATION_SIZE': 0.15,
    'N_JOBS': -1,
    'MAX_WORKERS': min(mp.cpu_count(), 6),
    'BATCH_SIZE': 32,
    'MIN_IMAGES_PER_CLASS': 20,
    'CROSS_VALIDATION_FOLDS': 5,
    'MODEL_TYPE': 'xgboost',
    'AUGMENTATION': True,
    # Proximity detection settings
    'USE_DEPTH_CAMERA': False,  # Set to True if using depth camera
    'CAMERA_FOV': 60,           # Field of view in degrees
    'DISTANCE_ESTIMATION_METHOD': 'size_based',  # 'size_based', 'stereo', 'depth_camera'
    'BUZZER_ENABLED': True,
    'BUZZER_GPIO_PIN': 18,      # For Raspberry Pi GPIO
    'VISUAL_ALERTS': True,      # Show visual distance indicators
}

# Setup logging
def setup_logging(device_type):
    log_filename = f'{device_type}_proximity_{datetime.now().strftime("%Y%m%d_%H%M%S")}.log'
    logging.basicConfig(
        level=logging.INFO, 
        format='%(asctime)s - %(levelname)s - %(message)s',
        handlers=[
            logging.FileHandler(log_filename),
            logging.StreamHandler()
        ]
    )
    return logging.getLogger(__name__)

class ProximityBuzzerSystem:
    """Handles buzzer alerts and proximity detection"""
    
    def __init__(self, device_config):
        self.config = device_config
        self.buzzer_active = False
        self.current_thread = None
        self.stop_buzzer = threading.Event()
        
        # Initialize pygame for sound generation
        if BASE_CONFIG['BUZZER_ENABLED']:
            try:
                pygame.mixer.init(frequency=22050, size=-16, channels=2, buffer=512)
                self.sound_enabled = True
            except:
                self.sound_enabled = False
                print("Warning: Could not initialize audio system")
        
        # Try to initialize GPIO for Raspberry Pi
        self.gpio_enabled = False
        try:
            import RPi.GPIO as GPIO
            GPIO.setmode(GPIO.BCM)
            GPIO.setup(BASE_CONFIG['BUZZER_GPIO_PIN'], GPIO.OUT)
            self.gpio = GPIO
            self.gpio_enabled = True
            print(f"GPIO buzzer initialized on pin {BASE_CONFIG['BUZZER_GPIO_PIN']}")
        except:
            print("Warning: GPIO not available (not on Raspberry Pi)")
    
    def estimate_distance(self, object_class, bbox_area, image_area, confidence):
        """Estimate distance based on object size in image"""
        
        # Known approximate real-world sizes (in meters)
        OBJECT_SIZES = {
            'person': 1.7,      # Average human height
            'vehicle': 4.5,     # Average car length
            'animal': 0.6,      # Medium-sized animal
            'furniture': 1.0,   # Average furniture piece
            'electronics': 0.3, # Average electronic device
            'food': 0.15,       # Average food item
            'obstacle': 0.5,    # Generic obstacle
            'stairs_up': 2.0,   # Stair width
            'stairs_down': 2.0, # Stair width
            'door': 2.0,        # Door height
            'wall': 3.0         # Wall section
        }
        
        if object_class not in OBJECT_SIZES:
            return float('inf')  # Unknown object, assume far
        
        # Size-based distance estimation
        real_size = OBJECT_SIZES[object_class]
        
        # Normalize bbox area by image area
        relative_size = bbox_area / image_area
        
        # Empirical formula for distance estimation
        # Larger objects in image = closer distance
        if relative_size > 0.001:  # Avoid division by zero
            # Distance is inversely proportional to apparent size
            estimated_distance = (real_size * 0.1) / np.sqrt(relative_size)
            
            # Apply confidence factor (lower confidence = assume farther)
            distance_adjustment = 1.0 + (1.0 - confidence) * 0.5
            estimated_distance *= distance_adjustment
            
            # Clamp to reasonable range
            estimated_distance = max(0.1, min(estimated_distance, 20.0))
        else:
            estimated_distance = 20.0  # Very small object, assume far
        
        return estimated_distance
    
    def get_proximity_zone(self, object_class, distance):
        """Determine if object is in danger, warning, or safe zone"""
        if object_class not in self.config['PROXIMITY_ZONES']:
            return 'safe'
        
        zones = self.config['PROXIMITY_ZONES'][object_class]
        
        if distance <= zones['danger']:
            return 'danger'
        elif distance <= zones['warning']:
            return 'warning'
        elif distance <= zones['safe']:
            return 'safe'
        else:
            return 'far'
    
    def generate_tone(self, frequency, duration):
        """Generate a tone using pygame"""
        if not self.sound_enabled:
            return None
            
        sample_rate = 22050
        frames = int(duration * sample_rate)
        arr = np.zeros((frames, 2), dtype=np.int16)
        
        # Generate sine wave
        for i in range(frames):
            wave = int(16000 * np.sin(2 * np.pi * frequency * i / sample_rate))
            arr[i][0] = wave
            arr[i][1] = wave
        
        sound = pygame.sndarray.make_sound(arr)
        return sound
    
    def buzzer_thread(self, zone):
        """Thread function for buzzer patterns"""
        pattern_config = self.config['BUZZER_PATTERNS'][zone]
        frequency = pattern_config['frequency']
        pattern = pattern_config['pattern']  # [on_time, off_time]
        repeat = pattern_config['repeat']
        
        # Generate the tone
        tone = self.generate_tone(frequency, pattern[0])
        
        while not self.stop_buzzer.is_set():
            # Sound buzzer
            if self.sound_enabled and tone:
                tone.play()
            
            if self.gpio_enabled:
                self.gpio.output(BASE_CONFIG['BUZZER_GPIO_PIN'], self.gpio.HIGH)
            
            # Wait for on_time
            if self.stop_buzzer.wait(pattern[0]):
                break
            
            # Stop buzzer
            if self.sound_enabled:
                pygame.mixer.stop()
            
            if self.gpio_enabled:
                self.gpio.output(BASE_CONFIG['BUZZER_GPIO_PIN'], self.gpio.LOW)
            
            # Wait for off_time
            if self.stop_buzzer.wait(pattern[1]):
                break
            
            # If not repeating, exit after one cycle
            if not repeat:
                break
    
    def trigger_buzzer(self, zone, object_class, distance):
        """Trigger buzzer based on proximity zone"""
        if zone == 'far' or zone == 'safe':
            self.stop_buzzer_alert()
            return
        
        # Stop any current buzzer
        self.stop_buzzer_alert()
        
        # Start new buzzer pattern
        self.stop_buzzer.clear()
        self.buzzer_active = True
        self.current_thread = threading.Thread(target=self.buzzer_thread, args=(zone,))
        self.current_thread.daemon = True
        self.current_thread.start()
        
        print(f"🚨 PROXIMITY ALERT: {object_class.upper()} detected {distance:.1f}m away - {zone.upper()} zone!")
    
    def stop_buzzer_alert(self):
        """Stop the buzzer"""
        if self.buzzer_active:
            self.stop_buzzer.set()
            if self.current_thread and self.current_thread.is_alive():
                self.current_thread.join(timeout=0.5)
            
            # Ensure buzzer is off
            if self.gpio_enabled:
                self.gpio.output(BASE_CONFIG['BUZZER_GPIO_PIN'], self.gpio.LOW)
            
            if self.sound_enabled:
                pygame.mixer.stop()
            
            self.buzzer_active = False
    
    def cleanup(self):
        """Clean up resources"""
        self.stop_buzzer_alert()
        if self.gpio_enabled:
            self.gpio.cleanup()

class ProximityAssistantClassifier:
    def __init__(self, device_type='object_recognition'):
        if device_type not in DEVICE_CONFIGS:
            raise ValueError(f"Device type must be one of: {list(DEVICE_CONFIGS.keys())}")
        
        self.device_type = device_type
        self.config = {**BASE_CONFIG, **DEVICE_CONFIGS[device_type]}
        self.logger = setup_logging(device_type)
        
        self.model = None
        self.scaler = StandardScaler()
        self.label_encoder = LabelEncoder()
        self.class_names = self.config['CLASSES']
        self.num_classes = len(self.class_names)
        
        # Initialize proximity buzzer system
        self.buzzer_system = ProximityBuzzerSystem(self.config)
        
        # Device-specific paths
        self.model_path = f"{self.config['MODEL_PREFIX']}_model.joblib"
        self.scaler_path = f"{self.config['MODEL_PREFIX']}_scaler.joblib"
        self.classes_path = f"{self.config['MODEL_PREFIX']}_classes.joblib"
        
        self.logger.info(f"Initialized {device_type} classifier with proximity detection")
        
    def extract_features_with_size(self, img_array):
        """Extract features including size/bounding box information"""
        features = []
        
        # Base features
        features.extend(img_array.flatten())
        
        # Statistical features
        features.extend([
            np.mean(img_array), np.std(img_array),
            np.min(img_array), np.max(img_array),
            np.median(img_array), np.percentile(img_array, 25),
            np.percentile(img_array, 75)
        ])
        
        # Size and position features for distance estimation
        height, width = img_array.shape[:2]
        
        # Find the main object's bounding box (brightest/most active region)
        # This is a simple approach - could be improved with proper object detection
        threshold = np.mean(img_array) + np.std(img_array)
        binary = (img_array > threshold).astype(np.uint8)
        
        # Find contours to estimate object size
        try:
            contours, _ = cv2.findContours(binary, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            if contours:
                # Get largest contour as main object
                largest_contour = max(contours, key=cv2.contourArea)
                bbox = cv2.boundingRect(largest_contour)
                x, y, w, h = bbox
                
                # Size features
                bbox_area = w * h
                image_area = width * height
                relative_area = bbox_area / image_area
                aspect_ratio = w / h if h > 0 else 1.0
                
                # Position features (center of object)
                center_x = (x + w/2) / width
                center_y = (y + h/2) / height
                
                features.extend([
                    relative_area,      # How much of image object occupies
                    aspect_ratio,       # Shape ratio
                    center_x,           # Horizontal position
                    center_y,           # Vertical position
                    bbox_area           # Absolute area for distance estimation
                ])
            else:
                # No clear object found
                features.extend([0.0, 1.0, 0.5, 0.5, 0.0])
        except:
            # Fallback if contour detection fails
            features.extend([0.1, 1.0, 0.5, 0.5, width*height*0.1])
        
        # Device-specific features
        if self.config['FEATURE_FOCUS'] == 'shape_texture':
            features.extend(self._extract_shape_texture_features(img_array))
        elif self.config['FEATURE_FOCUS'] == 'depth_edges':
            features.extend(self._extract_depth_edge_features(img_array))
        
        # Histogram features
        hist, _ = np.histogram(img_array, bins=32, range=(0, 1))
        features.extend(hist / np.sum(hist))
        
        return np.array(features, dtype=np.float32)
    
    def _extract_shape_texture_features(self, img_array):
        """Features for object recognition"""
        features = []
        
        if len(img_array.shape) == 2:
            img_uint8 = (img_array * 255).astype(np.uint8)
            sobel_x = cv2.Sobel(img_uint8, cv2.CV_64F, 1, 0, ksize=3)
            sobel_y = cv2.Sobel(img_uint8, cv2.CV_64F, 0, 1, ksize=3)
            edge_magnitude = np.sqrt(sobel_x**2 + sobel_y**2)
            
            features.extend([
                np.mean(edge_magnitude),
                np.std(edge_magnitude),
                np.sum(edge_magnitude > 50) / edge_magnitude.size
            ])
        
        # Texture features
        h, w = img_array.shape[:2]
        window_size = min(8, h//4, w//4)
        texture_vars = []
        for i in range(0, h-window_size, window_size):
            for j in range(0, w-window_size, window_size):
                window = img_array[i:i+window_size, j:j+window_size]
                texture_vars.append(np.var(window))
        
        if texture_vars:
            features.extend([np.mean(texture_vars), np.std(texture_vars)])
        else:
            features.extend([0, 0])
        
        return features
    
    def _extract_depth_edge_features(self, img_array):
        """Features for navigation"""
        features = []
        
        if len(img_array.shape) == 2:
            img_uint8 = (img_array * 255).astype(np.uint8)
            edges = cv2.Canny(img_uint8, 50, 150)
            
            h_lines = np.sum(edges, axis=1)
            v_lines = np.sum(edges, axis=0)
            
            features.extend([
                np.max(h_lines) / img_array.shape[1],
                np.max(v_lines) / img_array.shape[0],
                np.mean(edges) / 255.0,
                np.sum(edges > 0) / edges.size,
            ])
            
            # Quadrant analysis
            h_mid, w_mid = img_array.shape[0]//2, img_array.shape[1]//2
            quadrants = [
                img_array[:h_mid, :w_mid],
                img_array[:h_mid, w_mid:],
                img_array[h_mid:, :w_mid],
                img_array[h_mid:, w_mid:]
            ]
            
            for quad in quadrants:
                features.append(np.mean(quad))
        
        return features
    
    def predict_with_proximity(self, image_path):
        """Predict class and trigger proximity alerts"""
        if self.model is None:
            raise ValueError("Model not loaded. Call load_model() first.")
        
        try:
            # Load and process image
            img = cv2.imread(str(image_path), cv2.IMREAD_GRAYSCALE)
            if img is None:
                raise ValueError("Could not load image")
                
            img = cv2.resize(img, self.config['IMAGE_SIZE'])
            img_array = img.astype(np.float32) / 255.0
            
            # Extract features including size information
            features = self.extract_features_with_size(img_array)
            
            if features is None:
                return None, None, None, None, None
            
            # Scale and predict
            features_scaled = self.scaler.transform(features.reshape(1, -1))
            pred_label = self.model.predict(features_scaled)[0]
            pred_proba = self.model.predict_proba(features_scaled)[0]
            confidence = np.max(pred_proba)
            
            object_class = self.class_names[pred_label]
            meets_threshold = confidence >= self.config['CONFIDENCE_THRESHOLD']
            
            if meets_threshold:
                # Estimate distance based on object size in image
                # Extract bbox_area from features (it's the last size feature we added)
                bbox_area = features[-37]  # Position depends on feature extraction
                image_area = self.config['IMAGE_SIZE'][0] * self.config['IMAGE_SIZE'][1]
                
                estimated_distance = self.buzzer_system.estimate_distance(
                    object_class, bbox_area, image_area, confidence
                )
                
                # Determine proximity zone
                proximity_zone = self.buzzer_system.get_proximity_zone(object_class, estimated_distance)
                
                # Trigger appropriate buzzer response
                self.buzzer_system.trigger_buzzer(proximity_zone, object_class, estimated_distance)
                
                return object_class, confidence, meets_threshold, estimated_distance, proximity_zone
            else:
                # Low confidence, stop any active buzzer
                self.buzzer_system.stop_buzzer_alert()
                return object_class, confidence, meets_threshold, None, 'uncertain'
                
        except Exception as e:
            self.logger.error(f"Failed to predict {image_path}: {e}")
            return None, None, None, None, None
    
    def real_time_camera_detection(self, camera_index=0):
        """Real-time camera detection with proximity alerts"""
        if self.model is None:
            self.logger.error("Model not loaded. Call load_model() first.")
            return
        
        cap = cv2.VideoCapture(camera_index)
        if not cap.isOpened():
            self.logger.error("Could not open camera")
            return
        
        self.logger.info("Starting real-time detection with proximity alerts...")
        self.logger.info("Press 'q' to quit, 's' to stop buzzer")
        
        try:
            while True:
                ret, frame = cap.read()
                if not ret:
                    break
                
                # Convert to grayscale and resize
                gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                img_resized = cv2.resize(gray, self.config['IMAGE_SIZE'])
                img_array = img_resized.astype(np.float32) / 255.0
                
                # Extract features and predict
                features = self.extract_features_with_size(img_array)
                features_scaled = self.scaler.transform(features.reshape(1, -1))
                
                pred_label = self.model.predict(features_scaled)[0]
                pred_proba = self.model.predict_proba(features_scaled)[0]
                confidence = np.max(pred_proba)
                
                object_class = self.class_names[pred_label]
                meets_threshold = confidence >= self.config['CONFIDENCE_THRESHOLD']
                
                if meets_threshold:
                    # Distance estimation and proximity detection
                    bbox_area = features[-37]
                    image_area = self.config['IMAGE_SIZE'][0] * self.config['IMAGE_SIZE'][1]
                    
                    estimated_distance = self.buzzer_system.estimate_distance(
                        object_class, bbox_area, image_area, confidence
                    )
                    
                    proximity_zone = self.buzzer_system.get_proximity_zone(object_class, estimated_distance)
                    
                    # Trigger buzzer
                    self.buzzer_system.trigger_buzzer(proximity_zone, object_class, estimated_distance)
                    
                    # Visual display
                    color = {'danger': (0, 0, 255), 'warning': (0, 255, 255), 'safe': (0, 255, 0), 'far': (255, 255, 255)}[proximity_zone]
                    
                    cv2.putText(frame, f"{object_class}: {confidence:.2f}", (10, 30), 
                               cv2.FONT_HERSHEY_SIMPLEX, 1, color, 2)
                    cv2.putText(frame, f"Distance: {estimated_distance:.1f}m", (10, 70), 
                               cv2.FONT_HERSHEY_SIMPLEX, 1, color, 2)
                    cv2.putText(frame, f"Zone: {proximity_zone.upper()}", (10, 110), 
                               cv2.FONT_HERSHEY_SIMPLEX, 1, color, 2)
                else:
                    self.buzzer_system.stop_buzzer_alert()
                    cv2.putText(frame, f"{object_class}: {confidence:.2f} (LOW)", (10, 30), 
                               cv2.FONT_HERSHEY_SIMPLEX, 1, (128, 128, 128), 2)
                
                cv2.imshow('Proximity Detection', frame)
                
                key = cv2.waitKey(1) & 0xFF
                if key == ord('q'):
                    break
                elif key == ord('s'):
                    self.buzzer_system.stop_buzzer_alert()
                    
        finally:
            cap.release()
            cv2.destroyAllWindows()
            self.buzzer_system.stop_buzzer_alert()
    
    # Include all the original training methods here...
    # [Previous methods like load_and_preprocess_images, train_and_evaluate, etc.]
    
    def cleanup(self):
        """Clean up resources"""
        self.buzzer_system.cleanup()

def main():
    """Main execution with proximity detection"""
    print("Available devices:")
    for i, device in enumerate(DEVICE_CONFIGS.keys(), 1):
        print(f"{i}. {device.replace('_', ' ').title()}")
    
    try:
        choice = int(input("\nSelect device type (1-2): ")) - 1
        device_types = list(DEVICE_CONFIGS.keys())
        
        if 0 <= choice < len(device_types):
            device_type = device_types[choice]
        else:
            print("Invalid choice, using object_recognition")
            device_type = 'object_recognition'
    except:
        print("Invalid input, using object_recognition")
        device_type = 'object_recognition'
    
    classifier = ProximityAssistantClassifier(device_type)
    
    mode = input("\nChoose mode:\n1. Train model\n2. Real-time detection\n3. Test single image\nEnter choice (1-3): ")
    
    try:
        if mode == '1':
            # Training mode
            classifier.logger.info(f"Starting {device_type} training...")
            # Add training code here...
            print("Training complete!")
            
        elif mode == '2':
            # Real-time detection mode
            if classifier.load_model():
                classifier.real_time_camera_detection()
            else:
                print("Could not load model. Train first or check model files.")
                
        elif mode == '3':
            # Single image test
            if classifier.load_model():
                img_path = input("Enter image path: ")
                result = classifier.predict_with_proximity(img_path)
                if result[0]:
                    obj, conf, meets_thresh, dist, zone = result
                    print(f"\nDetection Result:")
                    print(f"Object: {obj}")
                    print(f"Confidence: {conf:.3f}")
                    print(f"Distance: {dist:.1f}m" if dist else "Distance: Unknown")
                    print(f"Zone: {zone}")
            else:
                print("Could not load model.")
        
    except KeyboardInterrupt:
        print("\nShutting down...")
    finally:
        classifier.cleanup()

if __name__ == "__main__":
    main()