import { chromium } from 'playwright';

const BASE = process.env.UI_URL || 'http://127.0.0.1:8501';
const SHOT_DIR = process.env.SCREENSHOT_DIR || 'screenshots';

async function run() {
  const browser = await chromium.launch({ headless: true });
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await context.newPage();

  console.log('1. Loading login page & testing password visibility toggle...');
  await page.goto(BASE, { waitUntil: 'networkidle' });
  await page.fill('input[placeholder*="admin"]', 'admin');
  await page.fill('input[type="password"]', 'Admin@12345');
  await page.click('button[aria-label="Toggle password visibility"]');
  await page.screenshot({ path: `${SHOT_DIR}/01_login.png`, fullPage: true });
  await page.click('button[type="submit"]');
  await page.waitForSelector('text=Today\'s Tasks Requiring Attention', { timeout: 15000 });
  await page.screenshot({ path: `${SHOT_DIR}/02_overview.png`, fullPage: true });

  console.log('2. Navigating to Enquiries & registering operational student...');
  await page.click('button:has-text("Enquiries")');
  await page.waitForSelector('text=Register New Student Enquiry');
  const phone = `98${Date.now().toString().slice(-8)}`;
  await page.fill('input[placeholder*="Aarav"]', 'Aarav Operational');
  await page.fill('input[placeholder*="Rajesh"]', 'Rajesh Operational');
  await page.fill('input[placeholder*="9876543210"]', phone);
  await page.click('button:has-text("Save Enquiry")');
  await page.waitForSelector('text=Enquiry registered successfully', { timeout: 15000 });
  await page.screenshot({ path: `${SHOT_DIR}/03_enquiries.png`, fullPage: true });

  console.log('3. Running Guided Admission Wizard -> Success & Compact Tracker...');
  await page.click('button:has-text("Admissions")');
  await page.waitForSelector('text=Step 1: Select Student Enquiry');
  await page.click('button:has-text("Aarav Operational")');
  await page.waitForSelector('text=Step 2: Confirm Course');
  await page.screenshot({ path: `${SHOT_DIR}/04_admission_wizard.png`, fullPage: true });
  await page.click('button:has-text("Next: Fee Structure")');
  await page.click('button:has-text("Next: First Payment")');
  await page.click('button:has-text("Next: Review Summary")');
  await page.check('input[type="checkbox"]');
  await page.click('button:has-text("Confirm Admission")');
  await page.waitForSelector('text=Admission Confirmed!', { timeout: 25000 });
  await page.click('button:has-text("Inspect All 12 Steps")');
  await page.screenshot({ path: `${SHOT_DIR}/05_admission_success_and_tracker.png`, fullPage: true });

  console.log('4. Demo Mode -> Complete Admission Demo & Visual Previews...');
  await page.click('button:has-text("Demo & Testing")');
  await page.waitForSelector('text=Complete Admission Demo');
  await page.click('button:has-text("Start Admission Demo")');
  await page.waitForSelector('text=Visual Application Previews', { timeout: 30000 });
  await page.screenshot({ path: `${SHOT_DIR}/06_geniecampus_preview.png`, fullPage: true });

  await page.click('button:has-text("DocuMind AI Receipt")');
  await page.waitForSelector('text=Download DocuMind PDF');
  await page.screenshot({ path: `${SHOT_DIR}/07_documind_receipt_preview.png`, fullPage: true });

  await page.click('button:has-text("Google Sheets")');
  await page.waitForSelector('text=Google Sheets Simulation');
  await page.screenshot({ path: `${SHOT_DIR}/08_google_sheets_preview.png`, fullPage: true });

  await page.click('button:has-text("WhatsApp Chat")');
  await page.waitForSelector('text=Parent Conversation');
  await page.screenshot({ path: `${SHOT_DIR}/09_whatsapp_preview.png`, fullPage: true });

  console.log('5. Demo Mode -> Complete Student Lifecycle (15 Steps)...');
  await page.click('button:has-text("2. Complete Student Lifecycle")');
  await page.click('button:has-text("Start 15-Step Lifecycle Demo")');
  await page.waitForSelector('text=15. Payment reminders stopped', { timeout: 45000 });
  await page.screenshot({ path: `${SHOT_DIR}/10_lifecycle_15_steps.png`, fullPage: true });

  console.log('6. Demo Mode -> Failure & Recovery Demo...');
  await page.click('button:has-text("3. Failure & Recovery Demo")');
  await page.click('button:has-text("Start Failure & Recovery Demo")');
  await page.waitForSelector('text=4. Duplicate prevention verified', { timeout: 30000 });
  await page.screenshot({ path: `${SHOT_DIR}/11_failure_recovery.png`, fullPage: true });

  console.log('7. Mobile Responsiveness (390x844)...');
  await page.setViewportSize({ width: 390, height: 844 });
  await page.click('button[aria-label="Open menu"]');
  await page.locator('button:has-text("Overview"):visible').click();
  await page.waitForSelector('text=Total Enquiries');
  await page.screenshot({ path: `${SHOT_DIR}/12_mobile_overview.png`, fullPage: true });

  console.log('ALL EXPANDED PLAYWRIGHT E2E CHECKS PASSED!');
  await browser.close();
}

run().catch((err) => {
  console.error('PLAYWRIGHT FAILED:', err);
  process.exit(1);
});
