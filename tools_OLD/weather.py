"""
Weather checking tool using Open-Meteo.
"""
import httpx
from typing import Dict, Any, Optional
from loguru import logger
from datetime import datetime

class WeatherTool:
    """Tool for checking current weather and forecast."""
    
    def __init__(self):
        self.geocoding_url = "https://geocoding-api.open-meteo.com/v1/search"
        self.weather_url = "https://api.open-meteo.com/v1/forecast"
        
        # Simple memory cache to avoid spamming the API
        self.cache = {}
        self.cache_ttl = 1800  # 30 minutes in seconds

    def _get_coordinates(self, city: str) -> Optional[Dict[str, float]]:
        """Get latitude and longitude for a city."""
        try:
            response = httpx.get(
                self.geocoding_url, 
                params={"name": city, "count": 1, "language": "en", "format": "json"}
            )
            response.raise_for_status()
            data = response.json()
            
            if "results" in data and len(data["results"]) > 0:
                result = data["results"][0]
                return {
                    "lat": result["latitude"],
                    "lon": result["longitude"],
                    "name": result["name"],
                    "country": result.get("country", "")
                }
            return None
        except Exception as e:
            logger.error(f"Error geocoding city {city}: {e}")
            return None
            
    def _get_wmo_code_description(self, code: int) -> str:
        """Map WMO weather codes to human-readable strings."""
        descriptions = {
            0: "Clear sky",
            1: "Mainly clear",
            2: "Partly cloudy",
            3: "Overcast",
            45: "Fog",
            48: "Depositing rime fog",
            51: "Light drizzle",
            53: "Moderate drizzle",
            55: "Dense drizzle",
            56: "Light freezing drizzle",
            57: "Dense freezing drizzle",
            61: "Slight rain",
            63: "Moderate rain",
            65: "Heavy rain",
            66: "Light freezing rain",
            67: "Heavy freezing rain",
            71: "Slight snow fall",
            73: "Moderate snow fall",
            75: "Heavy snow fall",
            77: "Snow grains",
            80: "Slight rain showers",
            81: "Moderate rain showers",
            82: "Violent rain showers",
            85: "Slight snow showers",
            86: "Heavy snow showers",
            95: "Thunderstorm",
            96: "Thunderstorm with slight hail",
            99: "Thunderstorm with heavy hail"
        }
        return descriptions.get(code, "Unknown condition")

    def get_current_weather(self, city: str = 'Hyderabad') -> Dict[str, Any]:
        """Get current weather for a city."""
        cache_key = f"current_{city.lower()}"
        now = datetime.now().timestamp()
        
        # Check cache
        if cache_key in self.cache:
            cache_entry = self.cache[cache_key]
            if now - cache_entry["timestamp"] < self.cache_ttl:
                return cache_entry["data"]
                
        try:
            coords = self._get_coordinates(city)
            if not coords:
                return {"success": False, "result": None, "message": f"Could not find coordinates for city: {city}"}
                
            params = {
                "latitude": coords["lat"],
                "longitude": coords["lon"],
                "current": "temperature_2m,relative_humidity_2m,weather_code,wind_speed_10m",
                "timezone": "auto"
            }
            
            response = httpx.get(self.weather_url, params=params)
            response.raise_for_status()
            data = response.json()
            
            current = data["current"]
            
            weather_data = {
                "city": coords["name"],
                "country": coords["country"],
                "temperature": current["temperature_2m"],
                "humidity": current["relative_humidity_2m"],
                "condition": self._get_wmo_code_description(current["weather_code"]),
                "wind_speed": current["wind_speed_10m"],
                "unit": "°C"
            }
            
            result = {"success": True, "result": weather_data, "message": f"Current weather in {coords['name']}"}
            
            # Update cache
            self.cache[cache_key] = {
                "timestamp": now,
                "data": result
            }
            
            return result
        except Exception as e:
            logger.error(f"Error fetching current weather for {city}: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def get_forecast(self, city: str = 'Hyderabad', days: int = 7) -> Dict[str, Any]:
        """Get weather forecast for a city."""
        cache_key = f"forecast_{city.lower()}_{days}"
        now = datetime.now().timestamp()
        
        # Check cache
        if cache_key in self.cache:
            cache_entry = self.cache[cache_key]
            if now - cache_entry["timestamp"] < self.cache_ttl:
                return cache_entry["data"]
                
        try:
            coords = self._get_coordinates(city)
            if not coords:
                return {"success": False, "result": None, "message": f"Could not find coordinates for city: {city}"}
                
            params = {
                "latitude": coords["lat"],
                "longitude": coords["lon"],
                "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_sum",
                "timezone": "auto",
                "forecast_days": min(16, max(1, days))
            }
            
            response = httpx.get(self.weather_url, params=params)
            response.raise_for_status()
            data = response.json()
            
            daily = data["daily"]
            forecast = []
            
            for i in range(len(daily["time"])):
                forecast.append({
                    "date": daily["time"][i],
                    "max_temp": daily["temperature_2m_max"][i],
                    "min_temp": daily["temperature_2m_min"][i],
                    "precipitation": daily["precipitation_sum"][i],
                    "condition": self._get_wmo_code_description(daily["weather_code"][i])
                })
            
            result = {"success": True, "result": {"city": coords["name"], "forecast": forecast}, "message": f"{days}-day forecast for {coords['name']}"}
            
            # Update cache
            self.cache[cache_key] = {
                "timestamp": now,
                "data": result
            }
            
            return result
        except Exception as e:
            logger.error(f"Error fetching forecast for {city}: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def get_weather_summary(self, city: str = 'Hyderabad') -> str:
        """Returns a human-readable weather summary."""
        res = self.get_current_weather(city)
        if not res["success"]:
            return f"Failed to get weather for {city}: {res['message']}"
            
        w = res["result"]
        return f"Current weather in {w['city']}, {w['country']}: {w['condition']}, {w['temperature']}{w['unit']} with {w['humidity']}% humidity and wind speed of {w['wind_speed']} km/h."

    def execute(self, action: str, **kwargs) -> Dict[str, Any]:
        """Execute a weather action."""
        actions = {
            "get_current_weather": self.get_current_weather,
            "get_forecast": self.get_forecast,
            "get_weather_summary": lambda **k: {"success": True, "result": self.get_weather_summary(**k), "message": "Generated weather summary"}
        }
        
        if action in actions:
            try:
                return actions[action](**kwargs)
            except TypeError as e:
                return {"success": False, "result": None, "message": f"Invalid arguments for {action}: {e}"}
        
        return {"success": False, "result": None, "message": f"Unknown action: {action}"}
