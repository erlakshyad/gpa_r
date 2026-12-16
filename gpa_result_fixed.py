import requests
from bs4 import BeautifulSoup
import csv
import time
import logging
from typing import Optional, Dict, List
from urllib.parse import urljoin
import re

# Configure logging with UTF-8 encoding
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('result_extraction.log', encoding='utf-8'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)


class GPAResultExtractor:
    def __init__(self, base_url: str = "http://gpamravati.ac.in/result_262/"):
        self.base_url = base_url
        self.result_url = urljoin(base_url, "result.php")
        # Single persistent session to maintain cookies
        self.session = requests.Session()
        self.session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'
        })
        self.captcha_validated = False
        self.results = []
        
    def get_captcha_code(self) -> Optional[str]:
        """
        Extract CAPTCHA code from the form page.
        The CAPTCHA is displayed as plain text in a div with id 'CaptchaDiv'
        """
        try:
            response = self.session.get(self.base_url, timeout=10)
            response.raise_for_status()
            soup = BeautifulSoup(response.content, 'html.parser')
            
            # Save full HTML for debugging
            with open('debug_full_page.html', 'w', encoding='utf-8') as f:
                f.write(response.text)
            logger.info("Full page HTML saved to debug_full_page.html")
            
            # Find the CaptchaDiv which contains the CAPTCHA code
            captcha_div = soup.find('td', {'id': 'CaptchaDiv'})
            
            if captcha_div:
                captcha_code = captcha_div.get_text(strip=True)
                logger.info(f"[CAPTCHA] Extracted code: {captcha_code}")
                return captcha_code
            else:
                # Try alternative method - search for the div in any way
                captcha_div = soup.find(attrs={'id': 'CaptchaDiv'})
                if captcha_div:
                    captcha_code = captcha_div.get_text(strip=True)
                    logger.info(f"[CAPTCHA] Extracted code (alt method): {captcha_code}")
                    return captcha_code
                else:
                    logger.error("Could not find CaptchaDiv element")
                    return None
                
        except Exception as e:
            logger.error(f"Failed to extract CAPTCHA: {e}")
            import traceback
            logger.error(traceback.format_exc())
            return None
    
    def submit_first_roll_with_captcha(self, roll_number: str, captcha_code: str) -> bool:
        """
        Submit the first roll number with CAPTCHA to establish valid session.
        
        Args:
            roll_number: First student roll number (e.g., '24CM012')
            captcha_code: CAPTCHA code extracted from page
            
        Returns:
            True if submission successful, False otherwise
        """
        try:
            # Prepare payload - note the field names from the form
            payload = {
                'regno': roll_number,
                'ucap_text': captcha_code,
                'cap_text': captcha_code,
                'Submit': 'Submit'
            }
            
            logger.info(f"Submitting roll {roll_number} with CAPTCHA code {captcha_code}...")
            
            # Submit directly to result.php (form action="result.php")
            response = self.session.post(
                urljoin(self.base_url, 'result.php'),
                data=payload,
                timeout=10,
                allow_redirects=False
            )
            response.raise_for_status()
            
            logger.info(f"Response status: {response.status_code}")
            logger.info(f"Response URL: {response.url}")
            logger.info(f"Response length: {len(response.text)} chars")
            
            # Save response for debugging
            with open('debug_response.html', 'w', encoding='utf-8') as f:
                f.write(response.text)
            logger.info("Response saved to debug_response.html")
            
            # Check for success indicators
            soup = BeautifulSoup(response.text, 'html.parser')
            
            # Look for marksheet table and key indicators
            has_course_info = 'Cr.Code' in response.text or 'Course Title' in response.text
            has_marks = 'Obtained' in response.text or 'obtained' in response.text
            has_name = 'Name' in response.text or 'name' in response.text
            has_table = soup.find('table') is not None
            
            logger.info(f"Has course info: {has_course_info}")
            logger.info(f"Has marks: {has_marks}")
            logger.info(f"Has name: {has_name}")
            logger.info(f"Has table: {has_table}")
            
            if (has_course_info or has_marks) and has_table:
                self.captcha_validated = True
                logger.info(f"[SUCCESS] Session established for {roll_number}")
                return True
            else:
                # Check for error messages
                if 'invalid' in response.text.lower() or 'error' in response.text.lower():
                    logger.error("Server returned error - likely wrong CAPTCHA or roll number")
                    logger.error(f"Response text: {response.text[:500]}")
                logger.warning(f"Response doesn't match expected marksheet format")
                return False
                
        except Exception as e:
            logger.error(f"Exception during submission: {e}")
            import traceback
            logger.error(traceback.format_exc())
            return False
    
    def submit_roll_number(self, roll_number: str) -> Optional[str]:
        """
        Submit a roll number using the existing valid session.
        
        Args:
            roll_number: Student roll number
            
        Returns:
            Response HTML if successful, None otherwise
        """
        if not self.captcha_validated:
            logger.error("Session not validated. Call submit_first_roll_with_captcha first.")
            return None
            
        try:
            payload = {
                'regno': roll_number,
                'Submit': 'Submit'
            }
            
            response = self.session.post(
                urljoin(self.base_url, 'result.php'),
                data=payload,
                timeout=10,
                allow_redirects=False
            )
            response.raise_for_status()
            
            # Verify we got a marksheet
            if 'Cr.Code' in response.text or 'Course Title' in response.text:
                logger.info(f"[OK] Retrieved results for {roll_number}")
                return response.text
            else:
                logger.warning(f"No valid marksheet found for {roll_number}")
                return None
                
        except Exception as e:
            logger.error(f"Failed to fetch results for {roll_number}: {e}")
            return None
    
    def extract_student_data(self, html_content: str, roll_number: str) -> Optional[Dict]:
        """
        Extract student name and subject marks from HTML marksheet.
        
        **FIXED VERSION**: Now correctly reads the "Total" column (index 7) which contains
        the pre-calculated subject totals from the server, instead of trying to sum
        individual components which may have inconsistent structures.
        """
        try:
            soup = BeautifulSoup(html_content, 'html.parser')
            
            # Extract student name
            student_name = "N/A"
            text = soup.get_text()
            
            # Look for "Name :" in the text
            name_match = re.search(r'Name\s*:\s*([A-Z\s]+?)(?:\n|Examination|$)', text)
            if name_match:
                student_name = name_match.group(1).strip()
            
            logger.info(f"Extracted name for {roll_number}: {student_name}")
            
            # Find marks table - look for all tables with border attribute
            tables = soup.find_all('table')
            if not tables:
                logger.warning(f"No tables found for {roll_number}")
                return None
            
            # The marks table is usually the one with many rows and nested tables
            # Find table that has "Cr.Code" header
            table = None
            for t in tables:
                if 'Cr.Code' in t.get_text():
                    table = t
                    break
            
            if not table:
                logger.warning(f"Could not find marks table for {roll_number}")
                return None
            
            total_max = 0
            total_obtained = 0
            subject_count = 0
            
            # Parse table rows - skip first 2 header rows
            rows = table.find_all('tr')
            logger.info(f"Found {len(rows)} rows in marks table for {roll_number}")
            
            for row_idx, row in enumerate(rows):
                # CRITICAL: Use recursive=False to only get direct td children, not nested ones
                cols = row.find_all('td', recursive=False)
                if len(cols) < 8:  # Need at least 8 columns including Total column
                    continue
                
                # First column should be course code
                course_code = cols[0].get_text(strip=True)
                
                # Skip header rows and empty rows
                if not course_code or course_code == 'Cr.Code' or course_code == '':
                    continue
                
                # Skip if this is a header row (contains Max/Obt)
                if 'Max' in course_code or 'Obt' in course_code:
                    continue
                
                try:
                    # Column 7 is the "Total" column which has the subject total
                    # Structure: <td><table><tr><td>Max</td><td>Obt</td></tr></table></td>
                    # OR for grade-only: <td><table><tr><td colspan="2">Grade A</td></tr></table></td>
                    
                    total_col = cols[7]
                    nested_table = total_col.find('table')
                    
                    if nested_table:
                        nested_cells = nested_table.find_all('td')
                        
                        # Check if this is a grade-only result (single cell with colspan)
                        if len(nested_cells) == 1:
                            # This is a grade-only subject (like "Grade A"), skip it
                            grade_text = nested_cells[0].get_text(strip=True)
                            logger.debug(f"  {course_code}: Grade-only ({grade_text}), skipping")
                            continue
                        
                        # Normal case: two cells with Max and Obt
                        if len(nested_cells) >= 2:
                            max_text = nested_cells[0].get_text(strip=True)
                            obt_text = nested_cells[1].get_text(strip=True)
                            
                            # Both must be digits and non-empty
                            if max_text and obt_text and max_text.isdigit() and obt_text.isdigit():
                                max_val = int(max_text)
                                obt_val = int(obt_text)
                                
                                # Only count non-zero max marks
                                if max_val > 0:
                                    total_max += max_val
                                    total_obtained += obt_val
                                    subject_count += 1
                                    logger.debug(f"  {course_code}: Total max={max_val}, obt={obt_val}")
                            else:
                                logger.debug(f"  {course_code}: Invalid Total values (max='{max_text}', obt='{obt_text}')")
                
                except (ValueError, IndexError, AttributeError) as e:
                    logger.debug(f"Error parsing row {row_idx}: {e}")
                    continue
            
            if subject_count == 0:
                logger.warning(f"No valid marks found for {roll_number} (parsed {len(rows)} rows)")
                return None
            
            # Calculate percentage
            percentage = (total_obtained / total_max * 100) if total_max > 0 else 0
            percentage = round(percentage, 2)
            
            logger.info(f"[EXTRACTED] {roll_number}: {student_name} - {total_obtained}/{total_max} = {percentage}%")
            
            return {
                'roll_number': roll_number,
                'name': student_name,
                'total_obtained': total_obtained,
                'total_max': total_max,
                'percentage': percentage
            }
            
        except Exception as e:
            logger.error(f"Error parsing HTML for {roll_number}: {e}")
            import traceback
            logger.error(traceback.format_exc())
            return None
    
    def process_all_students(self, first_roll: str, start_num: int = 1, end_num: int = 69) -> List[Dict]:
        """
        Process all student results in the range.
        """
        # First, extract CAPTCHA
        logger.info("Extracting CAPTCHA from form page...")
        captcha_code = self.get_captcha_code()
        
        if not captcha_code:
            logger.error("Failed to extract CAPTCHA code")
            return []
        
        logger.info(f"[OK] CAPTCHA extracted: {captcha_code}")
        print(f"\n[CAPTCHA] Code found: {captcha_code}")
        
        # Establish session with first roll and CAPTCHA
        if not self.submit_first_roll_with_captcha(first_roll, captcha_code):
            logger.error("Failed to establish valid session")
            return []
        
        # Extract data for first roll
        html = self.submit_roll_number(first_roll)
        if html:
            data = self.extract_student_data(html, first_roll)
            if data:
                self.results.append(data)
        
        # Process remaining rolls
        prefix = first_roll[:4]  # e.g., '24CM'
        first_num = int(first_roll[4:])
        
        for num in range(start_num, end_num + 1):
            if num == first_num:  # Skip first as already processed
                continue
                
            roll = f"{prefix}{num:03d}"
            logger.info(f"[{num}/{end_num}] Processing {roll}...")
            
            html = self.submit_roll_number(roll)
            if html:
                data = self.extract_student_data(html, roll)
                if data:
                    self.results.append(data)
            
            # Respectful delay between requests
            time.sleep(0.5)
        
        return self.results
    
    def save_to_csv(self, filename: str = "gpa_results.csv") -> bool:
        """
        Save results to CSV file, sorted by percentage (descending).
        """
        try:
            sorted_results = sorted(self.results, 
                                   key=lambda x: x['percentage'], 
                                   reverse=True)
            
            with open(filename, 'w', newline='', encoding='utf-8') as f:
                writer = csv.DictWriter(f, fieldnames=[
                    'Roll Number', 'Student Name', 'Total Obtained Marks', 
                    'Total Max Marks', 'Percentage'
                ])
                writer.writeheader()
                
                for result in sorted_results:
                    writer.writerow({
                        'Roll Number': result['roll_number'],
                        'Student Name': result['name'],
                        'Total Obtained Marks': result['total_obtained'],
                        'Total Max Marks': result['total_max'],
                        'Percentage': f"{result['percentage']:.2f}%"
                    })
            
            logger.info(f"Results saved to {filename}")
            return True
            
        except Exception as e:
            logger.error(f"Failed to save CSV: {e}")
            return False
    
    def print_ranked_list(self):
        """
        Print ranked list to console.
        """
        if not self.results:
            print("No results to display")
            return
        
        sorted_results = sorted(self.results, 
                               key=lambda x: x['percentage'], 
                               reverse=True)
        
        print("\n" + "="*90)
        print("GOVERNMENT POLYTECHNIC AMRAVATI - RANKED RESULTS".center(90))
        print("="*90)
        print(f"{'Rank':<6} {'Roll No.':<12} {'Name':<30} {'Obtained':<12} {'Max':<8} {'%':<8}")
        print("-"*90)
        
        for rank, result in enumerate(sorted_results, 1):
            name = result['name'][:29] if result['name'] != "N/A" else "N/A"
            print(f"{rank:<6} {result['roll_number']:<12} {name:<30} "
                  f"{result['total_obtained']:<12} {result['total_max']:<8} "
                  f"{result['percentage']:<8.2f}")
        
        print("="*90 + "\n")


def main():
    """
    Main execution function.
    """
    print("\n" + "="*80)
    print("GPA RESULT EXTRACTOR - GOVERNMENT POLYTECHNIC AMRAVATI".center(80))
    print("="*80)
    
    extractor = GPAResultExtractor()
    
    # Step 1: Get user input for roll number
    print("\n[Step 1] Enter your starting roll number")
    first_roll = input("Roll number (e.g., 24CM012): ").strip().upper()
    
    if not first_roll:
        print("ERROR: Roll number is required")
        return
    
    # Step 2: Process all students (CAPTCHA is auto-extracted)
    print(f"\n[Step 2] Processing students from {first_roll[:4]}001 to {first_roll[:4]}069...")
    print("This may take 1-2 minutes...\n")
    
    results = extractor.process_all_students(
        first_roll=first_roll,
        start_num=1,
        end_num=69
    )
    
    # Step 3: Display and save
    if results:
        print(f"\n[SUCCESS] Extracted {len(results)} student results\n")
        extractor.print_ranked_list()
        extractor.save_to_csv()
        print(f"[*] Results saved to: gpa_results.csv")
    else:
        print("\n[ERROR] No results extracted")
        print("Check logs for details")


if __name__ == "__main__":
    main()
