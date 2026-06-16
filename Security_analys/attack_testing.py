# test_security.py 
import requests

def test_sql_injection():
    print("Testing SQL Injection...")
    # Coba payload berbahaya
    payloads = [
        "' OR '1'='1' --",
        "'; DROP TABLE users; --",
        "' UNION SELECT username, password FROM users --"
    ]
    
    for payload in payloads:
        try:
            response = requests.post('http://localhost:5000/login', data={
                'username': payload,
                'password': 'test'
            }, timeout=5)
            
            # Debug: print status code
            print(f"Status: {response.status_code} untuk payload: {payload[:20]}...")
            
            if "Dashboard" in response.text:
                print(f"VULNERABLE dengan payload: {payload}")
                return True
        except requests.exceptions.ConnectionError:
            print("ERROR: Tidak bisa terhubung ke server. Pastikan Flask berjalan di localhost:5000")
            return False
        except Exception as e:
            print(f"Error: {e}")
    
    print("AMAN dari SQL Injection")
    return False

def test_xss():
    print("\nTesting XSS...")
    # Coba submit script
    xss_payload = "<script>alert('XSS')</script>"
    
    try:
        # Login dulu (butuh session)
        session = requests.Session()
        login_response = session.post('http://localhost:5000/login', data={
            'username': 'test',
            'password': 'test'
        }, timeout=5)
        
        print(f"Login status: {login_response.status_code}")
        
        # Submit form dengan XSS
        response = session.post('http://localhost:5000/kreator/create', data={
            'title': 'Test Campaign',
            'description': xss_payload,
            # ... field lainnya
        }, timeout=5)
        
        print(f"XSS submission status: {response.status_code}")
        print("XSS test completed")
    except Exception as e:
        print(f"Error dalam XSS test: {e}")

# TAMBAHKAN BAGIAN INI:
def main():
    print("=== Security Testing Tool ===")
    
    # Test 1: SQL Injection
    sql_vuln = test_sql_injection()
    
    # Test 2: XSS
    xss_vuln = test_xss()
    
    # Summary
    print("\n=== HASIL TESTING ===")
    print(f"SQL Injection: {'VULNERABLE' if sql_vuln else 'AMAN'}")
    # XSS test hanya demonstrasi, tidak return boolean
    
    print("\nTesting selesai!")

# Ini akan memastikan fungsi main() dijalankan saat script dieksekusi
if __name__ == "__main__":
    main()