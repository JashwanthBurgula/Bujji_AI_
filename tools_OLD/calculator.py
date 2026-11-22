"""
Math and calculation tool.
"""
import ast
import operator
import math
import httpx
from datetime import datetime, timedelta
from typing import Dict, Any
from loguru import logger

class CalculatorTool:
    """Tool for math, unit conversion, and date calculations."""
    
    def __init__(self):
        # Setup safe operators for AST evaluation
        self.operators = {
            ast.Add: operator.add,
            ast.Sub: operator.sub,
            ast.Mult: operator.mul,
            ast.Div: operator.truediv,
            ast.Pow: operator.pow,
            ast.BitXor: operator.xor,
            ast.USub: operator.neg
        }
        
        # Supported math functions
        self.functions = {
            "sin": math.sin,
            "cos": math.cos,
            "tan": math.tan,
            "sqrt": math.sqrt,
            "log": math.log,
            "log10": math.log10,
            "pi": math.pi,
            "e": math.e,
            "abs": abs,
            "round": round
        }
        
        # Unit conversion factors (base to unit)
        self.units = {
            # Length (base: meter)
            "m": 1.0,
            "km": 1000.0,
            "cm": 0.01,
            "mm": 0.001,
            "mi": 1609.34,
            "mile": 1609.34,
            "miles": 1609.34,
            "yd": 0.9144,
            "ft": 0.3048,
            "in": 0.0254,
            
            # Mass (base: kg)
            "kg": 1.0,
            "g": 0.001,
            "mg": 0.000001,
            "lb": 0.453592,
            "lbs": 0.453592,
            "oz": 0.0283495,
            
            # Volume (base: liter)
            "l": 1.0,
            "ml": 0.001,
            "gal": 3.78541,
            "qt": 0.946353,
            "pt": 0.473176,
            "cup": 0.236588,
        }
        
        self.exchange_rate_url = "https://api.frankfurter.app/latest"

    def _eval_expr(self, node):
        """Evaluate an AST node securely."""
        if isinstance(node, ast.Num):  # <number>
            return node.n
        elif isinstance(node, ast.BinOp):  # <left> <operator> <right>
            return self.operators[type(node.op)](self._eval_expr(node.left), self._eval_expr(node.right))
        elif isinstance(node, ast.UnaryOp):  # <operator> <operand> e.g., -1
            return self.operators[type(node.op)](self._eval_expr(node.operand))
        elif isinstance(node, ast.Call):  # Function call
            func_name = node.func.id
            if func_name in self.functions:
                args = [self._eval_expr(arg) for arg in node.args]
                return self.functions[func_name](*args)
            else:
                raise ValueError(f"Unsupported function: {func_name}")
        elif isinstance(node, ast.Name):  # Variable / Constant
            if node.id in self.functions:
                return self.functions[node.id]
            else:
                raise ValueError(f"Unknown variable/constant: {node.id}")
        elif hasattr(ast, 'Constant') and isinstance(node, ast.Constant): # Python 3.8+
            return node.value
        else:
            raise TypeError(f"Unsupported syntax: {type(node)}")

    def calculate(self, expression: str) -> Dict[str, Any]:
        """Evaluate a mathematical expression safely."""
        try:
            # Parse into AST and evaluate
            # Note: ast.parse doesn't handle ^ for power naturally in math strings, it uses **
            expr = expression.replace('^', '**')
            tree = ast.parse(expr, mode='eval')
            result = self._eval_expr(tree.body)
            return {"success": True, "result": result, "message": f"{expression} = {result}"}
        except Exception as e:
            logger.error(f"Failed to calculate '{expression}': {e}")
            return {"success": False, "result": None, "message": str(e)}

    def convert_units(self, value: float, from_unit: str, to_unit: str) -> Dict[str, Any]:
        """Convert between units."""
        from_unit = from_unit.lower()
        to_unit = to_unit.lower()
        
        try:
            # Special case for temperature
            if from_unit in ['c', 'celsius'] and to_unit in ['f', 'fahrenheit']:
                res = (value * 9/5) + 32
                return {"success": True, "result": res, "message": f"{value}°C = {res}°F"}
            elif from_unit in ['f', 'fahrenheit'] and to_unit in ['c', 'celsius']:
                res = (value - 32) * 5/9
                return {"success": True, "result": res, "message": f"{value}°F = {res}°C"}
                
            if from_unit not in self.units:
                return {"success": False, "result": None, "message": f"Unsupported unit: {from_unit}"}
            if to_unit not in self.units:
                return {"success": False, "result": None, "message": f"Unsupported unit: {to_unit}"}
                
            # Convert to base unit, then to target unit
            base_value = value * self.units[from_unit]
            target_value = base_value / self.units[to_unit]
            
            return {"success": True, "result": target_value, "message": f"{value} {from_unit} = {target_value} {to_unit}"}
        except Exception as e:
            logger.error(f"Error converting units: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def convert_currency(self, amount: float, from_currency: str, to_currency: str) -> Dict[str, Any]:
        """Convert currency using Frankfurter API."""
        from_currency = from_currency.upper()
        to_currency = to_currency.upper()
        
        try:
            if from_currency == to_currency:
                return {"success": True, "result": amount, "message": f"{amount} {from_currency} = {amount} {to_currency}"}
                
            params = {"amount": amount, "from": from_currency, "to": to_currency}
            response = httpx.get(self.exchange_rate_url, params=params)
            response.raise_for_status()
            data = response.json()
            
            converted_amount = data["rates"][to_currency]
            
            return {"success": True, "result": converted_amount, "message": f"{amount} {from_currency} = {converted_amount} {to_currency}"}
        except Exception as e:
            logger.error(f"Error converting currency: {e}")
            return {"success": False, "result": None, "message": f"Currency conversion failed. Make sure currency codes are valid (e.g., USD, EUR, INR). Error: {e}"}

    def calculate_date(self, expression: str) -> Dict[str, Any]:
        """Calculate date based on simple expressions."""
        try:
            today = datetime.now()
            expression = expression.lower().strip()
            
            # Simple keyword matching
            if expression in ["today", "now"]:
                res = today
            elif expression == "tomorrow":
                res = today + timedelta(days=1)
            elif expression == "yesterday":
                res = today - timedelta(days=1)
            elif "days from now" in expression or "days later" in expression:
                days = int(''.join(filter(str.isdigit, expression)))
                res = today + timedelta(days=days)
            elif "days ago" in expression:
                days = int(''.join(filter(str.isdigit, expression)))
                res = today - timedelta(days=days)
            elif "weeks from now" in expression:
                weeks = int(''.join(filter(str.isdigit, expression)))
                res = today + timedelta(weeks=weeks)
            else:
                return {"success": False, "result": None, "message": f"Could not parse date expression: {expression}"}
                
            formatted = res.strftime("%Y-%m-%d %H:%M:%S")
            return {"success": True, "result": formatted, "message": f"{expression.title()} is {formatted}"}
            
        except Exception as e:
            logger.error(f"Error calculating date for {expression}: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def execute(self, action: str, **kwargs) -> Dict[str, Any]:
        """Execute a calculator action."""
        actions = {
            "calculate": self.calculate,
            "convert_units": self.convert_units,
            "convert_currency": self.convert_currency,
            "calculate_date": self.calculate_date
        }
        
        if action in actions:
            try:
                return actions[action](**kwargs)
            except TypeError as e:
                return {"success": False, "result": None, "message": f"Invalid arguments for {action}: {e}"}
        
        return {"success": False, "result": None, "message": f"Unknown action: {action}"}
