(() => {
    const loginPanel = document.querySelector(".login");
    const signupPanel = document.getElementById("sign-in");
    const loginSwitch = document.querySelector(".login-switch");
    const signupSwitch = document.querySelector(".signup-switch");
    const signupToggle = document.querySelector(".login-signup");
    const backToLogin = document.querySelector(".sign-in-back");
    const loginSubmitButton = document.querySelector(".login-button");
    const signupSubmitButton = document.querySelector(".sign-in-button");
    const loginForm = document.querySelector(".login-fields");
    const signupForm = document.querySelector(".sign-in-fields");
    const loginPassword = document.querySelector(".login-password");
    const signupPasswords = [
        document.querySelector(".sign-in-password"),
        document.querySelector(".sign-in-confirm-password"),
    ];
    const emailPattern = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;

    const showPrompt = (message) => {
        if (message) {
            window.alert(message);
        }
    };

    const togglePasswordVisibility = (passwords, button, showLabel, hideLabel) => {
        const shouldShow = passwords[0].type === "password";
        passwords.forEach((password) => {
            password.type = shouldShow ? "text" : "password";
        });
        button.textContent = shouldShow ? hideLabel : showLabel;
        button.setAttribute("aria-label", shouldShow ? "Hide password" : "Show password");
        button.setAttribute("aria-pressed", String(shouldShow));
    };

    loginSwitch.hidden = loginPanel.hidden;
    signupSwitch.hidden = signupPanel.hidden;
    loginSubmitButton.hidden = loginPanel.hidden;
    signupSubmitButton.hidden = signupPanel.hidden;
    signupToggle.setAttribute("aria-expanded", String(!signupPanel.hidden));

    signupToggle.addEventListener("click", () => {
        loginPanel.hidden = true;
        signupPanel.hidden = false;
        loginSwitch.hidden = true;
        signupSwitch.hidden = false;
        loginSubmitButton.hidden = true;
        signupSubmitButton.hidden = false;
        signupToggle.setAttribute("aria-expanded", "true");
        document.getElementById("signup-name").focus();
    });

    backToLogin.addEventListener("click", () => {
        signupPanel.hidden = true;
        loginPanel.hidden = false;
        signupSwitch.hidden = true;
        loginSwitch.hidden = false;
        signupSubmitButton.hidden = true;
        loginSubmitButton.hidden = false;
        signupToggle.setAttribute("aria-expanded", "false");
        document.getElementById("login-email").focus();
    });

    document.querySelector(".login-show-password").addEventListener("click", (event) => {
        togglePasswordVisibility([loginPassword], event.currentTarget, "Show", "Hide");
    });

    document.querySelector(".sign-in-show-password").addEventListener("click", (event) => {
        togglePasswordVisibility(signupPasswords, event.currentTarget, "Show", "Hide");
    });

    document.querySelector(".login-forgot-password").addEventListener("click", () => {
        showPrompt("Please contact the administrator to reset your password.");
    });

    loginForm.addEventListener("submit", (event) => {
        const email = loginForm.elements.email.value.trim();
        const password = loginForm.elements.password.value;
        if (!email || !emailPattern.test(email)) {
            event.preventDefault();
            showPrompt("Enter a valid email address.");
            loginForm.elements.email.focus();
            return;
        }
        if (!password) {
            event.preventDefault();
            showPrompt("Enter your password.");
            loginForm.elements.password.focus();
        }
    });

    signupForm.addEventListener("submit", (event) => {
        const values = {
            name: signupForm.elements.name.value.trim(),
            email: signupForm.elements.email.value.trim(),
            phone: signupForm.elements.phone_number.value.trim(),
            department: signupForm.elements.department.value,
            identity: signupForm.elements.roll_or_employee_id.value.trim(),
            gender: signupForm.elements.gender.value,
            role: signupForm.elements.role.value,
            password: signupForm.elements.password.value,
            confirmPassword: signupForm.elements.confirm_password.value,
        };
        const required = [
            ["name", "Enter your name.", signupForm.elements.name],
            ["email", "Enter your email address.", signupForm.elements.email],
            ["phone", "Enter your phone number.", signupForm.elements.phone_number],
            ["department", "Select a department.", signupForm.elements.department],
            ["identity", "Enter your 5-digit Roll Number / Employee ID.", signupForm.elements.roll_or_employee_id],
            ["gender", "Select your gender.", document.getElementById("signup-gender-male")],
            ["role", "Select Student or Faculty.", document.getElementById("signup-role-student")],
            ["password", "Enter a password.", signupForm.elements.password],
            ["confirmPassword", "Confirm your password.", signupForm.elements.confirm_password],
        ];
        for (const [field, message, input] of required) {
            if (!values[field]) {
                event.preventDefault();
                showPrompt(message);
                input.focus();
                return;
            }
        }
        if (!emailPattern.test(values.email)) {
            event.preventDefault();
            showPrompt("Enter a valid email address.");
            signupForm.elements.email.focus();
            return;
        }
        if (!/^[0-9]{10}$/.test(values.phone)) {
            event.preventDefault();
            showPrompt("Phone number must contain exactly 10 digits.");
            signupForm.elements.phone_number.focus();
            return;
        }
        if (!/^[0-9]{5}$/.test(values.identity)) {
            event.preventDefault();
            showPrompt("Roll Number / Employee ID must contain exactly 5 digits.");
            signupForm.elements.roll_or_employee_id.focus();
            return;
        }
        if (values.password.length < 8) {
            event.preventDefault();
            showPrompt("Password must be at least 8 characters.");
            signupForm.elements.password.focus();
            return;
        }
        if (values.password !== values.confirmPassword) {
            event.preventDefault();
            showPrompt("Passwords do not match.");
            signupForm.elements.confirm_password.focus();
        }
    });

    const shell = document.querySelector(".auth-shell");
    const pageAlert = shell ? shell.getAttribute("data-page-alert") : "";
    if (pageAlert) {
        showPrompt(pageAlert);
    }
})();
